"""Semantic layer: a YAML KPI catalog compiled into safe, parameterized DuckDB SQL.

Trust model
-----------
* The catalog is *trusted-but-verified* configuration: it is code-reviewed like source code, and
  every SQL expression in it is still checked against a strict token allow-list at load time
  (known columns + a small set of aggregate keywords). No sub-queries, no table functions,
  no statement separators, no comments.
* Everything that comes from a caller (an LLM agent) is *untrusted*: KPI names, dimension names,
  filter keys must match catalog entries exactly, and filter values / dates are only ever bound
  as query parameters - they never touch the SQL text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from importlib import resources
from pathlib import Path
from typing import Any

import yaml

IDENTIFIER_RE = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
KPI_TYPES = ("ratio", "additive")
UNITS = ("ratio", "seconds", "count", "hours", "score")
GOOD_DIRECTIONS = ("up", "down", "neutral")
GRAINS = ("day", "week", "month")
TIME_DIMENSIONS = ("day", "week", "month")
MAX_FILTER_VALUES = 100

# Keywords/functions an expression may use. Anything else must be a declared column.
ALLOWED_SQL_WORDS = frozenset(
    {
        "SUM", "COUNT", "AVG", "MIN", "MAX", "FILTER", "WHERE", "AND", "OR", "NOT", "IS",
        "NULL", "TRUE", "FALSE", "CASE", "WHEN", "THEN", "ELSE", "END", "CAST", "AS",
        "DOUBLE", "INTEGER", "BIGINT", "COALESCE", "NULLIF", "IN", "BETWEEN", "DISTINCT",
    }
)  # fmt: skip
_EXPR_ALLOWED_CHARS = re.compile(r"^[A-Za-z0-9_\s()*/+\-,<>=!.']+$")
_STRING_LITERAL = re.compile(r"'[A-Za-z0-9_ ]*'")
_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class CatalogError(ValueError):
    """Raised when the KPI catalog is invalid."""


class QueryValidationError(ValueError):
    """Raised when a caller-supplied query request is not allowed by the catalog."""


@dataclass(frozen=True)
class Dimension:
    name: str
    column: str
    description: str


@dataclass(frozen=True)
class Source:
    name: str
    table: str
    date_column: str
    columns: tuple[str, ...]
    dimensions: tuple[str, ...]


@dataclass(frozen=True)
class KPI:
    name: str
    label: str
    description: str
    type: str
    unit: str
    good_direction: str
    grain: str
    source: str
    dimensions: tuple[str, ...]
    numerator: str | None = None
    denominator: str | None = None
    expression: str | None = None
    synonyms: tuple[str, ...] = ()
    related_kpis: tuple[str, ...] = ()

    @property
    def allowed_time_dimensions(self) -> tuple[str, ...]:
        return TIME_DIMENSIONS[TIME_DIMENSIONS.index(self.grain) :]

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "name": self.name,
            "label": self.label,
            "description": self.description,
            "type": self.type,
            "unit": self.unit,
            "good_direction": self.good_direction,
            "grain": self.grain,
            "source": self.source,
            "dimensions": list(self.dimensions),
            "time_dimensions": list(self.allowed_time_dimensions),
            "synonyms": list(self.synonyms),
            "related_kpis": list(self.related_kpis),
        }
        if self.type == "ratio":
            out["numerator"] = self.numerator
            out["denominator"] = self.denominator
        else:
            out["expression"] = self.expression
        return out


@dataclass(frozen=True)
class CompiledQuery:
    sql: str
    params: tuple[Any, ...]
    group_by: tuple[str, ...]


@dataclass
class Catalog:
    dimensions: dict[str, Dimension]
    sources: dict[str, Source]
    kpis: dict[str, KPI]
    raw_yaml: str = field(default="", repr=False)

    # ------------------------------------------------------------------ loading
    @classmethod
    def default_path(cls) -> Path:
        return Path(str(resources.files("analytics_mcp") / "catalog" / "kpis.yaml"))

    @classmethod
    def load(cls, path: str | Path | None = None) -> Catalog:
        text = Path(path or cls.default_path()).read_text(encoding="utf-8")
        return cls.from_yaml(text)

    @classmethod
    def from_yaml(cls, text: str) -> Catalog:
        try:
            data = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            raise CatalogError(f"catalog is not valid YAML: {exc}") from exc
        if not isinstance(data, dict):
            raise CatalogError("catalog must be a mapping")
        catalog = cls._from_dict(data)
        catalog.raw_yaml = text
        return catalog

    @classmethod
    def _from_dict(cls, data: dict[str, Any]) -> Catalog:
        dims: dict[str, Dimension] = {}
        for name, spec in _require(data, "dimensions", dict).items():
            _check_identifier(name, "dimension name")
            if name in TIME_DIMENSIONS:
                raise CatalogError(f"dimension name '{name}' is reserved for time grains")
            spec = spec or {}
            column = spec.get("column", name)
            _check_identifier(column, f"column of dimension '{name}'")
            dims[name] = Dimension(name, column, str(spec.get("description", "")).strip())

        sources: dict[str, Source] = {}
        for name, spec in _require(data, "sources", dict).items():
            _check_identifier(name, "source name")
            table = _require(spec, "table", str)
            date_column = _require(spec, "date_column", str)
            columns = tuple(_require(spec, "columns", list))
            source_dims = tuple(spec.get("dimensions", []))
            for ident in (table, date_column, *columns):
                _check_identifier(ident, f"identifier in source '{name}'")
            if date_column not in columns:
                raise CatalogError(f"source '{name}': date_column must be listed in columns")
            for d in source_dims:
                if d not in dims:
                    raise CatalogError(f"source '{name}' references unknown dimension '{d}'")
                if dims[d].column not in columns:
                    raise CatalogError(f"source '{name}' lacks column for dimension '{d}'")
            sources[name] = Source(name, table, date_column, columns, source_dims)

        kpis: dict[str, KPI] = {}
        for spec in _require(data, "kpis", list):
            kpi = _parse_kpi(spec, dims, sources)
            if kpi.name in kpis:
                raise CatalogError(f"duplicate KPI name '{kpi.name}'")
            kpis[kpi.name] = kpi
        for kpi in kpis.values():
            for rel in kpi.related_kpis:
                if rel not in kpis:
                    raise CatalogError(f"KPI '{kpi.name}' has unknown related KPI '{rel}'")
        if not kpis:
            raise CatalogError("catalog defines no KPIs")
        return cls(dims, sources, kpis)

    # ------------------------------------------------------------------ lookups
    def get_kpi(self, name: str) -> KPI:
        if not isinstance(name, str) or name not in self.kpis:
            raise QueryValidationError(
                f"unknown KPI {name!r}; available: {', '.join(sorted(self.kpis))}"
            )
        return self.kpis[name]

    # ------------------------------------------------------------------ compiling
    def compile(
        self,
        kpi_name: str,
        start: date,
        end: date,
        group_by: list[str] | tuple[str, ...] | None = None,
        filters: dict[str, Any] | None = None,
    ) -> CompiledQuery:
        """Compile a KPI request into parameterized SQL.

        Only catalog-declared identifiers are interpolated (and they were validated at load
        time); every caller-provided *value* is passed as a bound parameter.
        """
        kpi = self.get_kpi(kpi_name)
        source = self.sources[kpi.source]
        if not isinstance(start, date) or not isinstance(end, date):
            raise QueryValidationError("start and end must be dates")
        if start > end:
            raise QueryValidationError(f"start {start} is after end {end}")

        group_by = list(group_by or [])
        if len(set(group_by)) != len(group_by):
            raise QueryValidationError("group_by contains duplicates")
        select_parts: list[str] = []
        for g in group_by:
            select_parts.append(f"{self._group_expression(kpi, source, g)} AS {_quote(g)}")

        params: list[Any] = [start, end]
        where = [f"{_quote(source.date_column)} >= ?", f"{_quote(source.date_column)} <= ?"]
        for key, raw in (filters or {}).items():
            if key not in kpi.dimensions:
                raise QueryValidationError(
                    f"cannot filter KPI '{kpi.name}' by {key!r}; allowed: {list(kpi.dimensions)}"
                )
            values = _normalize_filter_values(key, raw)
            placeholders = ", ".join("?" for _ in values)
            where.append(f"{_quote(self.dimensions[key].column)} IN ({placeholders})")
            params.extend(values)

        if kpi.type == "ratio":
            measures = [
                f"CAST({kpi.numerator} AS DOUBLE) AS numerator",
                f"CAST({kpi.denominator} AS DOUBLE) AS denominator",
                f"CAST({kpi.numerator} AS DOUBLE) / NULLIF(CAST({kpi.denominator} AS DOUBLE), 0)"
                " AS value",
            ]
        else:
            measures = [
                f"CAST({kpi.expression} AS DOUBLE) AS numerator",
                "CAST(NULL AS DOUBLE) AS denominator",
                f"CAST({kpi.expression} AS DOUBLE) AS value",
            ]

        sql = f"SELECT {', '.join(select_parts + measures)}\nFROM {_quote(source.table)}\n"
        sql += "WHERE " + "\n  AND ".join(where)
        if group_by:
            positions = ", ".join(str(i + 1) for i in range(len(group_by)))
            sql += f"\nGROUP BY {positions}\nORDER BY {positions}"
        return CompiledQuery(sql=sql, params=tuple(params), group_by=tuple(group_by))

    def _group_expression(self, kpi: KPI, source: Source, name: str) -> str:
        if not isinstance(name, str):
            raise QueryValidationError("group_by entries must be strings")
        if name in TIME_DIMENSIONS:
            if name not in kpi.allowed_time_dimensions:
                raise QueryValidationError(
                    f"KPI '{kpi.name}' has grain '{kpi.grain}'; cannot group by '{name}'"
                )
            col = _quote(source.date_column)
            return col if name == "day" else f"CAST(date_trunc('{name}', {col}) AS DATE)"
        if name not in kpi.dimensions:
            allowed = list(kpi.dimensions) + list(kpi.allowed_time_dimensions)
            raise QueryValidationError(
                f"cannot group KPI '{kpi.name}' by {name!r}; allowed: {allowed}"
            )
        return _quote(self.dimensions[name].column)


# ---------------------------------------------------------------------- helpers
def _require(spec: Any, key: str, typ: type) -> Any:
    if not isinstance(spec, dict) or key not in spec:
        raise CatalogError(f"missing required field '{key}'")
    value = spec[key]
    if not isinstance(value, typ):
        raise CatalogError(f"field '{key}' must be of type {typ.__name__}")
    return value


def _check_identifier(value: Any, what: str) -> None:
    if not isinstance(value, str) or not IDENTIFIER_RE.match(value):
        raise CatalogError(f"invalid {what}: {value!r} (must match {IDENTIFIER_RE.pattern})")


def _quote(identifier: str) -> str:
    # Identifiers reaching here were validated against IDENTIFIER_RE; quoting is belt-and-braces.
    if not IDENTIFIER_RE.match(identifier):
        raise QueryValidationError(f"unsafe identifier {identifier!r}")
    return f'"{identifier}"'


def validate_expression(expr: Any, columns: tuple[str, ...], where: str) -> str:
    """Validate a catalog SQL expression against a token allow-list."""
    if not isinstance(expr, str) or not expr.strip():
        raise CatalogError(f"{where}: expression must be a non-empty string")
    if "--" in expr or "/*" in expr or ";" in expr:
        raise CatalogError(f"{where}: comments and statement separators are not allowed")
    if not _EXPR_ALLOWED_CHARS.match(expr):
        raise CatalogError(f"{where}: expression contains disallowed characters")
    stripped = _STRING_LITERAL.sub("''", expr)
    if "'" in stripped.replace("''", ""):
        raise CatalogError(f"{where}: only simple string literals are allowed")
    allowed_columns = set(columns)
    for word in _WORD.findall(stripped):
        if word.upper() in ALLOWED_SQL_WORDS or word in allowed_columns:
            continue
        raise CatalogError(f"{where}: '{word}' is not an allowed keyword or a known column")
    if stripped.count("(") != stripped.count(")"):
        raise CatalogError(f"{where}: unbalanced parentheses")
    return expr.strip()


def _parse_kpi(spec: Any, dims: dict[str, Dimension], sources: dict[str, Source]) -> KPI:
    if not isinstance(spec, dict):
        raise CatalogError("each KPI must be a mapping")
    name = _require(spec, "name", str)
    _check_identifier(name, "KPI name")
    where = f"KPI '{name}'"
    kpi_type = _require(spec, "type", str)
    if kpi_type not in KPI_TYPES:
        raise CatalogError(f"{where}: type must be one of {KPI_TYPES}")
    unit = _require(spec, "unit", str)
    if unit not in UNITS:
        raise CatalogError(f"{where}: unit must be one of {UNITS}")
    good = _require(spec, "good_direction", str)
    if good not in GOOD_DIRECTIONS:
        raise CatalogError(f"{where}: good_direction must be one of {GOOD_DIRECTIONS}")
    grain = spec.get("grain", "day")
    if grain not in GRAINS:
        raise CatalogError(f"{where}: grain must be one of {GRAINS}")
    source_name = _require(spec, "source", str)
    if source_name not in sources:
        raise CatalogError(f"{where}: unknown source '{source_name}'")
    source = sources[source_name]
    kpi_dims = tuple(spec.get("dimensions", source.dimensions))
    for d in kpi_dims:
        if d not in source.dimensions:
            raise CatalogError(f"{where}: dimension '{d}' is not available on '{source_name}'")
    description = _require(spec, "description", str).strip()

    numerator = denominator = expression = None
    if kpi_type == "ratio":
        numerator = validate_expression(spec.get("numerator"), source.columns, f"{where} numerator")
        denominator = validate_expression(
            spec.get("denominator"), source.columns, f"{where} denominator"
        )
        if "expression" in spec:
            raise CatalogError(f"{where}: ratio KPIs use numerator/denominator, not expression")
    else:
        expression = validate_expression(
            spec.get("expression"), source.columns, f"{where} expression"
        )
        if "numerator" in spec or "denominator" in spec:
            raise CatalogError(f"{where}: additive KPIs use expression only")

    return KPI(
        name=name,
        label=str(spec.get("label", name.replace("_", " ").title())),
        description=description,
        type=kpi_type,
        unit=unit,
        good_direction=good,
        grain=grain,
        source=source_name,
        dimensions=kpi_dims,
        numerator=numerator,
        denominator=denominator,
        expression=expression,
        synonyms=tuple(str(s).lower() for s in spec.get("synonyms", [])),
        related_kpis=tuple(spec.get("related_kpis", [])),
    )


def _normalize_filter_values(key: str, raw: Any) -> list[str]:
    values = raw if isinstance(raw, (list, tuple)) else [raw]
    if not values:
        raise QueryValidationError(f"filter {key!r} has no values")
    if len(values) > MAX_FILTER_VALUES:
        raise QueryValidationError(f"filter {key!r} has more than {MAX_FILTER_VALUES} values")
    out = []
    for v in values:
        if not isinstance(v, (str, int)) or isinstance(v, bool):
            raise QueryValidationError(f"filter {key!r} values must be strings")
        out.append(str(v))
    return out
