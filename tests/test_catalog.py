from __future__ import annotations

from datetime import date

import pytest
import yaml

from analytics_mcp import Catalog, CatalogError
from analytics_mcp.semantic import GOOD_DIRECTIONS, UNITS


def _base() -> dict:
    return {
        "dimensions": {"queue": {"column": "queue", "description": "q"}},
        "sources": {
            "contacts": {
                "table": "contacts",
                "date_column": "contact_date",
                "columns": ["contact_date", "queue", "abandoned"],
                "dimensions": ["queue"],
            }
        },
        "kpis": [
            {
                "name": "abandon_rate",
                "description": "d",
                "type": "ratio",
                "numerator": "COUNT(*) FILTER (WHERE abandoned)",
                "denominator": "COUNT(*)",
                "unit": "ratio",
                "good_direction": "down",
                "source": "contacts",
            }
        ],
    }


def _load(spec: dict) -> Catalog:
    return Catalog.from_yaml(yaml.safe_dump(spec))


def test_bundled_catalog_is_valid(catalog: Catalog):
    assert len(catalog.kpis) >= 8
    for kpi in catalog.kpis.values():
        assert kpi.description
        assert kpi.unit in UNITS
        assert kpi.good_direction in GOOD_DIRECTIONS
        assert set(kpi.dimensions) <= set(catalog.sources[kpi.source].dimensions)
        for rel in kpi.related_kpis:
            assert rel in catalog.kpis


def test_every_kpi_compiles_for_every_dimension(catalog: Catalog):
    for kpi in catalog.kpis.values():
        for group in [[], *[[d] for d in kpi.dimensions], ["week"], ["month", *kpi.dimensions]]:
            compiled = catalog.compile(kpi.name, date(2026, 1, 1), date(2026, 1, 31), group)
            assert compiled.sql.startswith("SELECT")
            assert compiled.params[:2] == (date(2026, 1, 1), date(2026, 1, 31))


def test_minimal_catalog_loads():
    cat = _load(_base())
    assert list(cat.kpis) == ["abandon_rate"]
    assert cat.kpis["abandon_rate"].dimensions == ("queue",)


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda s: s["kpis"][0].update(unit="furlongs"), "unit"),
        (lambda s: s["kpis"][0].update(good_direction="sideways"), "good_direction"),
        (lambda s: s["kpis"][0].update(type="median"), "type"),
        (lambda s: s["kpis"][0].update(grain="hour"), "grain"),
        (lambda s: s["kpis"][0].update(source="nope"), "unknown source"),
        (lambda s: s["kpis"][0].update(dimensions=["region"]), "not available"),
        (lambda s: s["kpis"][0].update(related_kpis=["ghost"]), "unknown related"),
        (lambda s: s["kpis"][0].pop("description"), "description"),
        (lambda s: s["kpis"][0].update(name="Bad-Name"), "invalid KPI name"),
        (lambda s: s["kpis"].append(dict(s["kpis"][0])), "duplicate"),
        (lambda s: s["kpis"][0].update(expression="COUNT(*)"), "numerator/denominator"),
        (lambda s: s["sources"]["contacts"].update(dimensions=["region"]), "unknown dimension"),
        (lambda s: s["sources"]["contacts"].update(table='contacts"; DROP'), "invalid"),
        (lambda s: s["dimensions"].update(week={"column": "x"}), "reserved"),
    ],
)
def test_invalid_catalogs_are_rejected(mutate, message):
    spec = _base()
    mutate(spec)
    with pytest.raises(CatalogError, match=message):
        _load(spec)


@pytest.mark.parametrize(
    "expression",
    [
        "COUNT(*); DROP TABLE contacts",
        "COUNT(*) -- comment",
        "COUNT(*) /* comment */",
        "(SELECT COUNT(*) FROM contacts)",
        "SUM(secret_column)",
        "COUNT(*) FROM read_csv('C:/secrets.csv')",
        "getenv('HOME')",
        "COUNT(*) UNION ALL SELECT 1",
        "COUNT(*) FILTER (WHERE queue = 'x'' OR 1=1')",
        'COUNT(*) FILTER (WHERE queue = "billing")',
        "COUNT(",
    ],
)
def test_unsafe_expressions_are_rejected(expression):
    spec = _base()
    spec["kpis"][0]["numerator"] = expression
    with pytest.raises(CatalogError):
        _load(spec)


def test_simple_string_literals_are_allowed():
    spec = _base()
    spec["kpis"][0]["numerator"] = "COUNT(*) FILTER (WHERE queue = 'billing')"
    assert _load(spec).kpis["abandon_rate"].numerator.endswith("'billing')")
