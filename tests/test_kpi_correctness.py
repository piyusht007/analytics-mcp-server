"""KPI values from the engine vs. values worked out by hand / independently with Arrow."""

from __future__ import annotations

from datetime import date

import pyarrow.compute as pc
import pytest

from analytics_mcp.engine import load_table

# Hand computation for the six contacts in conftest.TINY_CONTACTS (both days):
#   offered = 6, abandoned = C3, C6                      -> abandon_rate = 2/6
#   handled = C1, C2, C4, C5; handle = 300+200+400+100   -> AHT = 1000/4 = 250s
#   handled waits = 10+40+20+25                          -> ASA = 95/4 = 23.75s
#   answered <= 30s = C1, C4, C5                         -> service_level = 3/6 = 0.5
#   resolved first contact = C1, C4, C5                  -> FCR = 3/4 = 0.75
#   transferred = C2                                     -> transfer_rate = 1/4 = 0.25
#   csat responses = 5, 3, 4                             -> CSAT = 12/3 = 4.0
#   scheduled hours = 80+40+80+48                        -> 248
EXPECTED_TOTALS = {
    "contacts_offered": 6,
    "abandon_rate": 2 / 6,
    "avg_handle_time": 250.0,
    "avg_speed_of_answer": 23.75,
    "service_level": 0.5,
    "first_contact_resolution": 0.75,
    "transfer_rate": 0.25,
    "csat_score": 4.0,
    "scheduled_agent_hours": 248,
}


@pytest.mark.parametrize("kpi, expected", EXPECTED_TOTALS.items())
def test_totals_match_hand_computation(tiny_engine, kpi, expected):
    result = tiny_engine.query_kpi(kpi, "2026-01-01", "2026-01-02")
    assert len(result["rows"]) == 1
    assert result["rows"][0]["value"] == pytest.approx(expected, abs=1e-6)


def test_group_by_queue_matches_hand_computation(tiny_engine):
    rows = tiny_engine.query_kpi("avg_handle_time", "2026-01-01", "2026-01-02", ["queue"])["rows"]
    got = {r["queue"]: r["value"] for r in rows}
    # billing: (300+200+100)/3 = 200; sales: only C4 handled -> 400
    assert got == pytest.approx({"billing": 200.0, "sales": 400.0})

    rows = tiny_engine.query_kpi("abandon_rate", "2026-01-01", "2026-01-02", ["queue"])["rows"]
    assert {r["queue"]: r["value"] for r in rows} == pytest.approx({"billing": 0.0, "sales": 2 / 3})


def test_group_by_day_and_filters(tiny_engine):
    rows = tiny_engine.query_kpi(
        "scheduled_agent_hours", "2026-01-01", "2026-01-02", ["day"], {"queue": "sales"}
    )["rows"]
    assert [(r["day"], r["value"]) for r in rows] == [("2026-01-01", 40), ("2026-01-02", 48)]

    one_day = tiny_engine.query_kpi("service_level", "2026-01-02", "2026-01-02")["rows"][0]
    # 2026-01-02: C4 (20s), C5 (25s) answered in SL; C6 abandoned -> 2/3
    assert one_day["value"] == pytest.approx(2 / 3)


def test_compare_periods_direction(tiny_engine):
    # AHT day1 = (300+200)/2 = 250, day2 = (400+100)/2 = 250 -> unchanged
    cmp = tiny_engine.compare_periods("avg_handle_time", "2026-01-01", "2026-01-02")
    assert cmp["direction"] == "unchanged"
    # ASA day1 = (10+40)/2 = 25, day2 = (20+25)/2 = 22.5 -> lower is better -> improved
    cmp = tiny_engine.compare_periods("avg_speed_of_answer", "2026-01-01", "2026-01-02")
    assert cmp["abs_change"] == pytest.approx(-2.5)
    assert cmp["direction"] == "improved"


def test_full_dataset_matches_independent_arrow_computation(engine, data_dir):
    contacts = load_table(data_dir, "contacts")
    feb = contacts.filter(
        (pc.field("contact_date") >= pc.scalar(date(2026, 2, 1)))
        & (pc.field("contact_date") <= pc.scalar(date(2026, 2, 28)))
        & (pc.field("queue") == "billing")
    )
    handled = feb.filter(pc.field("handled"))
    expected_aht = pc.sum(handled["handle_time_sec"]).as_py() / handled.num_rows
    expected_abandon = pc.sum(pc.cast(feb["abandoned"], "int64")).as_py() / feb.num_rows

    flt = {"queue": ["billing"]}
    aht = engine.query_kpi("avg_handle_time", "2026-02-01", "2026-02-28", filters=flt)
    abandon = engine.query_kpi("abandon_rate", "2026-02-01", "2026-02-28", filters=flt)
    offered = engine.query_kpi("contacts_offered", "2026-02-01", "2026-02-28", filters=flt)
    assert aht["rows"][0]["value"] == pytest.approx(expected_aht, abs=1e-5)
    assert abandon["rows"][0]["value"] == pytest.approx(expected_abandon, abs=1e-6)
    assert offered["rows"][0]["value"] == feb.num_rows


def test_parquet_and_delta_give_identical_results(catalog, tmp_path, engine):
    from analytics_mcp import AnalyticsEngine
    from analytics_mcp.data.generate import write_dataset

    parquet_engine = AnalyticsEngine(catalog, write_dataset(tmp_path, fmt="parquet"))
    for kpi in ("abandon_rate", "avg_handle_time", "scheduled_agent_hours"):
        a = engine.query_kpi(kpi, "2026-01-01", "2026-03-31", ["month"])["rows"]
        b = parquet_engine.query_kpi(kpi, "2026-01-01", "2026-03-31", ["month"])["rows"]
        assert a == b
