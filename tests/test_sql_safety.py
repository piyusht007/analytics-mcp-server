from __future__ import annotations

from datetime import date

import duckdb
import pytest

from analytics_mcp import QueryValidationError

JAN1, JAN31 = date(2026, 1, 1), date(2026, 1, 31)


@pytest.mark.parametrize(
    "group_by",
    [
        ["queue; DROP TABLE contacts"],
        ['queue" FROM contacts --'],
        ["handle_time_sec"],  # a real column, but not a whitelisted dimension
        ["contact_id"],
        ["hour"],
        [1],
        ["queue", "queue"],
    ],
)
def test_group_by_must_be_whitelisted(catalog, group_by):
    with pytest.raises(QueryValidationError):
        catalog.compile("abandon_rate", JAN1, JAN31, group_by)


@pytest.mark.parametrize(
    "filters",
    [
        {"queue = 'billing' OR 1=1 --": "x"},
        {"contact_id": "C0000001"},
        {"queue": []},
        {"queue": [{"nested": "dict"}]},
        {"queue": ["v"] * 101},
    ],
)
def test_filter_keys_and_value_types_are_validated(catalog, filters):
    with pytest.raises(QueryValidationError):
        catalog.compile("abandon_rate", JAN1, JAN31, None, filters)


def test_filter_values_are_bound_parameters_not_sql(catalog, engine):
    payload = "billing' OR '1'='1"
    compiled = catalog.compile("abandon_rate", JAN1, JAN31, None, {"queue": [payload]})
    assert payload not in compiled.sql
    assert payload in compiled.params
    # The injection attempt is just an unknown queue name -> no matching rows.
    result = engine.query_kpi(
        "abandon_rate", "2026-01-01", "2026-01-31", filters={"queue": payload}
    )
    assert result["rows"][0]["denominator"] == 0
    assert result["rows"][0]["value"] is None


def test_dates_are_validated(engine):
    with pytest.raises(QueryValidationError):
        engine.query_kpi("abandon_rate", "2026-01-01'; DROP TABLE contacts; --", "2026-01-31")
    with pytest.raises(QueryValidationError):
        engine.query_kpi("abandon_rate", "2026-02-01", "2026-01-01")
    with pytest.raises(QueryValidationError):
        engine.compare_periods("abandon_rate", "last quarter", "2026-03")


def test_unknown_kpi_is_rejected(engine):
    with pytest.raises(QueryValidationError, match="unknown KPI"):
        engine.query_kpi("abandon_rate; DROP TABLE contacts", "2026-01-01", "2026-01-31")


def test_time_grain_must_respect_kpi_grain(catalog):
    sql = catalog.compile("abandon_rate", JAN1, JAN31, ["week"]).sql
    assert "date_trunc('week'" in sql


def test_connection_is_locked_down(engine):
    con = engine._con
    with pytest.raises(duckdb.Error):
        con.execute("SELECT * FROM read_csv('pyproject.toml')").fetchall()
    with pytest.raises(duckdb.Error):
        con.execute("SET enable_external_access = true")
    # Tables are still queryable after lockdown.
    assert con.execute("SELECT COUNT(*) FROM contacts").fetchone()[0] > 0
