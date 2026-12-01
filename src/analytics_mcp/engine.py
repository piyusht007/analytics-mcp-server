"""Query engine: DuckDB over Delta/Parquet, driven exclusively by the semantic layer."""

from __future__ import annotations

import threading
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from .periods import Period, format_delta, format_value, parse_date
from .semantic import KPI, Catalog, QueryValidationError

MAX_ROWS = 5000
_EPS = 1e-12


def load_table(data_dir: Path, table: str) -> pa.Table:
    """Load ``table`` from ``data_dir`` - a Delta table directory, a Parquet file or directory."""
    path = data_dir / table
    if (path / "_delta_log").is_dir():
        from deltalake import DeltaTable

        return DeltaTable(str(path)).to_pyarrow_dataset().to_table()
    if path.with_suffix(".parquet").is_file():
        return pq.read_table(path.with_suffix(".parquet"))
    if path.is_dir():
        return pq.read_table(path)
    raise FileNotFoundError(f"no Delta table or Parquet data for '{table}' under {data_dir}")


def _round(value: float | None, digits: int = 6) -> float | None:
    return None if value is None else round(float(value), digits)


class AnalyticsEngine:
    """Executes catalog KPIs against an in-process, locked-down DuckDB connection."""

    def __init__(
        self,
        catalog: Catalog,
        data_dir: str | Path | None = None,
        tables: dict[str, pa.Table] | None = None,
    ) -> None:
        self.catalog = catalog
        self._lock = threading.Lock()
        self._con = duckdb.connect(":memory:")
        needed = {s.table for s in catalog.sources.values()}
        tables = dict(tables or {})
        for name in sorted(needed - set(tables)):
            if data_dir is None:
                raise ValueError(f"table '{name}' not provided and no data_dir given")
            tables[name] = load_table(Path(data_dir), name)
        for name in sorted(needed):
            self._con.register(name, tables[name])
        # Defence in depth: even if a malicious expression slipped through, DuckDB cannot read
        # files, reach the network or install extensions, and settings cannot be changed back.
        self._con.execute("SET enable_external_access = false")
        self._con.execute("SET lock_configuration = true")
        self.coverage = self._coverage()

    # ------------------------------------------------------------------ internals
    def _coverage(self) -> dict[str, dict[str, str | None]]:
        out: dict[str, dict[str, str | None]] = {}
        for src in self.catalog.sources.values():
            lo, hi = self._con.execute(
                f'SELECT MIN("{src.date_column}"), MAX("{src.date_column}") FROM "{src.table}"'
            ).fetchone()
            out[src.name] = {
                "start": lo.isoformat() if lo else None,
                "end": hi.isoformat() if hi else None,
            }
        return out

    def _run(
        self,
        kpi_name: str,
        start: date,
        end: date,
        group_by: list[str] | None = None,
        filters: dict[str, Any] | None = None,
    ) -> tuple[list[dict[str, Any]], str, tuple[Any, ...]]:
        compiled = self.catalog.compile(kpi_name, start, end, group_by, filters)
        with self._lock:
            cur = self._con.execute(compiled.sql, list(compiled.params))
            cols = [d[0] for d in cur.description]
            rows = cur.fetchmany(MAX_ROWS + 1)
        if len(rows) > MAX_ROWS:
            raise QueryValidationError(f"result exceeds {MAX_ROWS} rows; add filters or coarsen")
        result = []
        for row in rows:
            rec = dict(zip(cols, row, strict=True))
            for k, v in rec.items():
                if isinstance(v, date):
                    rec[k] = v.isoformat()
            result.append(rec)
        return result, compiled.sql, compiled.params

    def _total(self, kpi: KPI, period: Period, filters: dict[str, Any] | None) -> dict[str, Any]:
        rows, _, _ = self._run(kpi.name, period.start, period.end, None, filters)
        row = rows[0]
        if kpi.type == "additive" and row["value"] is None:
            row["value"] = row["numerator"] = 0.0
        return row

    @staticmethod
    def _direction(kpi: KPI, delta: float | None) -> str:
        if delta is None:
            return "unknown"
        if abs(delta) < _EPS:
            return "unchanged"
        if kpi.good_direction == "neutral":
            return "increased" if delta > 0 else "decreased"
        good = (delta > 0) == (kpi.good_direction == "up")
        return "improved" if good else "worsened"

    # ------------------------------------------------------------------ public API
    def list_kpis(self) -> dict[str, Any]:
        return {
            "kpis": [
                {
                    "name": k.name,
                    "label": k.label,
                    "description": k.description,
                    "unit": k.unit,
                    "good_direction": k.good_direction,
                    "dimensions": list(k.dimensions),
                }
                for k in self.catalog.kpis.values()
            ],
            "data_coverage": self.coverage,
        }

    def describe_kpi(self, kpi_name: str) -> dict[str, Any]:
        kpi = self.catalog.get_kpi(kpi_name)
        info = kpi.to_dict()
        info["dimension_details"] = {
            d: self.catalog.dimensions[d].description for d in kpi.dimensions
        }
        info["data_coverage"] = self.coverage[kpi.source]
        return info

    def query_kpi(
        self,
        kpi_name: str,
        start: str | date,
        end: str | date,
        group_by: list[str] | None = None,
        filters: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        kpi = self.catalog.get_kpi(kpi_name)
        start_d, end_d = parse_date(start, "start"), parse_date(end, "end")
        rows, sql, params = self._run(kpi.name, start_d, end_d, group_by, filters)
        for r in rows:
            r["value"] = _round(r["value"])
            r["numerator"] = _round(r["numerator"])
            r["denominator"] = _round(r["denominator"])
            r["formatted"] = format_value(kpi.unit, r["value"])
        return {
            "kpi": kpi.name,
            "unit": kpi.unit,
            "start": start_d.isoformat(),
            "end": end_d.isoformat(),
            "group_by": list(group_by or []),
            "filters": filters or {},
            "rows": rows,
            "sql": sql,
            "params": [p.isoformat() if isinstance(p, date) else p for p in params],
        }

    def compare_periods(
        self,
        kpi_name: str,
        period_a: Any,
        period_b: Any,
        filters: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        kpi = self.catalog.get_kpi(kpi_name)
        pa_, pb = Period.parse(period_a), Period.parse(period_b)
        a, b = self._total(kpi, pa_, filters), self._total(kpi, pb, filters)
        va, vb = a["value"], b["value"]
        delta = None if va is None or vb is None else vb - va
        pct = None if delta is None or abs(va) < _EPS else delta / abs(va)
        direction = self._direction(kpi, delta)
        return {
            "kpi": kpi.name,
            "unit": kpi.unit,
            "good_direction": kpi.good_direction,
            "filters": filters or {},
            "period_a": {
                **pa_.to_dict(),
                "value": _round(va),
                "formatted": format_value(kpi.unit, va),
            },
            "period_b": {
                **pb.to_dict(),
                "value": _round(vb),
                "formatted": format_value(kpi.unit, vb),
            },
            "abs_change": _round(delta),
            "pct_change": _round(pct, 4),
            "direction": direction,
            "summary": (
                f"{kpi.label} {direction}: {format_value(kpi.unit, va)} -> "
                f"{format_value(kpi.unit, vb)} ({format_delta(kpi.unit, delta)})"
            ),
        }

    def explain_change(
        self,
        kpi_name: str,
        period_a: Any,
        period_b: Any,
        dimensions: list[str] | None = None,
        filters: dict[str, Any] | None = None,
        top_n: int = 5,
    ) -> dict[str, Any]:
        """Decompose the change of a KPI between two periods, per dimension.

        For ratio KPIs ``R = sum_i w_i * r_i`` (``w_i`` = segment share of the denominator,
        ``r_i`` = segment rate) and the change of each segment is split exactly into

        * rate effect ``= w_mid * (r_b - r_a)``          - the segment itself got better/worse
        * mix effect  ``= (w_b - w_a) * (r_mid - R_mid)`` - the segment's weight shifted

        using midpoint weights, so the effects over a dimension sum to ``R_b - R_a`` exactly.
        For additive KPIs the contribution is simply the segment's own change.
        """
        kpi = self.catalog.get_kpi(kpi_name)
        pa_, pb = Period.parse(period_a), Period.parse(period_b)
        if not isinstance(top_n, int) or not 1 <= top_n <= 50:
            raise QueryValidationError("top_n must be an integer between 1 and 50")
        dims = list(dimensions) if dimensions else list(kpi.dimensions)
        for d in dims:
            if d not in kpi.dimensions:
                raise QueryValidationError(
                    f"cannot explain KPI '{kpi.name}' by {d!r}; allowed: {list(kpi.dimensions)}"
                )
        if filters:
            dims = [d for d in dims if d not in filters] or dims

        total_a, total_b = self._total(kpi, pa_, filters), self._total(kpi, pb, filters)
        va, vb = total_a["value"], total_b["value"]
        if va is None or vb is None:
            raise QueryValidationError("KPI is undefined (no data) in one of the periods")
        delta = vb - va

        breakdown = []
        all_segments = []
        for dim in dims:
            segs = self._decompose(kpi, dim, pa_, pb, filters, total_a, total_b)
            segs.sort(key=lambda s: abs(s["contribution"]), reverse=True)
            for s in segs:
                s["share_of_change"] = (
                    _round(s["contribution"] / delta, 4) if abs(delta) > _EPS else None
                )
            all_segments.extend(segs)
            shown = segs[:top_n]
            residual = sum(s["contribution"] for s in segs[top_n:])
            top = segs[0] if segs else None
            breakdown.append(
                {
                    "dimension": dim,
                    "segments_total": len(segs),
                    "top_segment": top["segment"] if top else None,
                    "top_share_of_change": top["share_of_change"] if top else None,
                    "segments": [_rounded_segment(s) for s in shown],
                    "other_segments_contribution": _round(residual),
                }
            )
        breakdown.sort(key=lambda b: abs(b["top_share_of_change"] or 0), reverse=True)
        all_segments.sort(key=lambda s: abs(s["contribution"]), reverse=True)
        drivers = [_rounded_segment(s) for s in all_segments[:top_n]]
        direction = self._direction(kpi, delta)

        return {
            "kpi": kpi.name,
            "unit": kpi.unit,
            "good_direction": kpi.good_direction,
            "filters": filters or {},
            "period_a": {
                **pa_.to_dict(),
                "value": _round(va),
                "formatted": format_value(kpi.unit, va),
            },
            "period_b": {
                **pb.to_dict(),
                "value": _round(vb),
                "formatted": format_value(kpi.unit, vb),
            },
            "abs_change": _round(delta),
            "direction": direction,
            "method": (
                "midpoint shift-share: rate_effect + mix_effect per segment; each dimension's "
                "contributions sum to abs_change"
                if kpi.type == "ratio"
                else "additive: contribution = segment value_b - value_a"
            ),
            "top_drivers": drivers,
            "by_dimension": breakdown,
            "narrative": _narrative(kpi, va, vb, delta, direction, drivers),
        }

    def _decompose(
        self,
        kpi: KPI,
        dim: str,
        pa_: Period,
        pb: Period,
        filters: dict[str, Any] | None,
        total_a: dict[str, Any],
        total_b: dict[str, Any],
    ) -> list[dict[str, Any]]:
        rows_a, _, _ = self._run(kpi.name, pa_.start, pa_.end, [dim], filters)
        rows_b, _, _ = self._run(kpi.name, pb.start, pb.end, [dim], filters)
        by_a = {r[dim]: r for r in rows_a}
        by_b = {r[dim]: r for r in rows_b}
        segments = []
        for seg in sorted(set(by_a) | set(by_b)):
            ra, rb = by_a.get(seg), by_b.get(seg)
            if kpi.type == "additive":
                xa = (ra or {}).get("value") or 0.0
                xb = (rb or {}).get("value") or 0.0
                segments.append(
                    {
                        "dimension": dim,
                        "segment": seg,
                        "value_a": xa,
                        "value_b": xb,
                        "contribution": xb - xa,
                        "rate_effect": None,
                        "mix_effect": None,
                        "dominant_effect": "volume",
                    }
                )
                continue
            den_a_total, den_b_total = total_a["denominator"] or 0.0, total_b["denominator"] or 0.0
            n_a, d_a = ((ra or {}).get("numerator") or 0.0), ((ra or {}).get("denominator") or 0.0)
            n_b, d_b = ((rb or {}).get("numerator") or 0.0), ((rb or {}).get("denominator") or 0.0)
            w_a = d_a / den_a_total if den_a_total else 0.0
            w_b = d_b / den_b_total if den_b_total else 0.0
            r_a = n_a / d_a if d_a else None
            r_b = n_b / d_b if d_b else None
            if r_a is None and r_b is None:
                continue
            r_a = r_b if r_a is None else r_a
            r_b = r_a if r_b is None else r_b
            r_mid, w_mid = (r_a + r_b) / 2, (w_a + w_b) / 2
            big_r_mid = (total_a["value"] + total_b["value"]) / 2
            rate = w_mid * (r_b - r_a)
            mix = (w_b - w_a) * (r_mid - big_r_mid)
            segments.append(
                {
                    "dimension": dim,
                    "segment": seg,
                    "value_a": r_a,
                    "value_b": r_b,
                    "weight_a": w_a,
                    "weight_b": w_b,
                    "rate_effect": rate,
                    "mix_effect": mix,
                    "contribution": rate + mix,
                    "dominant_effect": "rate" if abs(rate) >= abs(mix) else "mix",
                }
            )
        return segments


def _rounded_segment(s: dict[str, Any]) -> dict[str, Any]:
    return {k: (_round(v) if isinstance(v, float) else v) for k, v in s.items()}


def _narrative(
    kpi: KPI, va: float, vb: float, delta: float, direction: str, drivers: list[dict[str, Any]]
) -> str:
    text = (
        f"{kpi.label} {direction} from {format_value(kpi.unit, va)} to "
        f"{format_value(kpi.unit, vb)} ({format_delta(kpi.unit, delta)})."
    )
    if not drivers or abs(delta) < _EPS:
        return text
    top = drivers[0]
    share = top.get("share_of_change")
    share_txt = f", {share * 100:.0f}% of the change" if share is not None else ""
    text += (
        f" Largest driver: {top['dimension']}={top['segment']} "
        f"({format_delta(kpi.unit, top['contribution'])}{share_txt}"
    )
    if kpi.type == "ratio":
        text += (
            f"; mainly {top['dominant_effect']} effect - segment value "
            f"{format_value(kpi.unit, top['value_a'])} -> "
            f"{format_value(kpi.unit, top['value_b'])}, share of volume "
            f"{top['weight_a'] * 100:.0f}% -> {top['weight_b'] * 100:.0f}%"
        )
    return text + ")."
