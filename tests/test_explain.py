"""explain_change must recover the anomalies injected by the data generator."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from analytics_mcp import AnalyticsEngine, QueryValidationError
from analytics_mcp.data.generate import (
    AHT_SPIKE_END,
    AHT_SPIKE_QUEUE,
    AHT_SPIKE_START,
    STAFFING_CUT_QUEUE,
)

from .conftest import TINY_STAFFING, contacts_table, staffing_table


def _period(start: date, end: date) -> str:
    return f"{start.isoformat()}/{end.isoformat()}"


def _segment(result: dict, dimension: str, segment: str) -> dict:
    block = next(b for b in result["by_dimension"] if b["dimension"] == dimension)
    return next(s for s in block["segments"] if s["segment"] == segment)


def test_abandon_rate_jump_is_attributed_to_billing_rate_effect(engine):
    result = engine.explain_change("abandon_rate", "2026-02", "2026-03")
    assert result["direction"] == "worsened"
    top = result["top_drivers"][0]
    assert (top["dimension"], top["segment"]) == ("queue", STAFFING_CUT_QUEUE)
    assert top["dominant_effect"] == "rate"
    assert top["share_of_change"] > 0.8
    assert result["by_dimension"][0]["dimension"] == "queue"
    assert "queue=billing" in result["narrative"]


def test_staffing_drop_is_visible_in_related_kpi(engine):
    assert "scheduled_agent_hours" in engine.describe_kpi("abandon_rate")["related_kpis"]
    cmp = engine.compare_periods(
        "scheduled_agent_hours", "2026-02", "2026-03", filters={"queue": [STAFFING_CUT_QUEUE]}
    )
    assert cmp["pct_change"] < -0.3
    explained = engine.explain_change("scheduled_agent_hours", "2026-02", "2026-03")
    assert explained["top_drivers"][0]["segment"] == STAFFING_CUT_QUEUE


def test_aht_spike_is_attributed_to_technical_support(engine):
    week_before = _period(AHT_SPIKE_START - timedelta(days=7), AHT_SPIKE_START - timedelta(days=1))
    spike_week = _period(AHT_SPIKE_START, AHT_SPIKE_END)
    result = engine.explain_change("avg_handle_time", week_before, spike_week)
    assert result["direction"] == "worsened"
    assert result["abs_change"] > 30
    top = result["top_drivers"][0]
    assert (top["dimension"], top["segment"]) == ("queue", AHT_SPIKE_QUEUE)
    assert top["dominant_effect"] == "rate"
    assert top["value_b"] / top["value_a"] > 1.4


def test_chat_growth_shows_up_as_mix_effect(engine):
    result = engine.explain_change("avg_handle_time", "2026-01", "2026-02", dimensions=["channel"])
    assert result["direction"] == "improved"
    segs = result["by_dimension"][0]["segments"]
    total_mix = sum(s["mix_effect"] for s in segs)
    total_rate = sum(s["rate_effect"] for s in segs)
    assert total_mix < 0
    assert abs(total_mix) > abs(total_rate)
    chat = _segment(result, "channel", "chat")
    assert chat["weight_b"] > chat["weight_a"]
    assert chat["dominant_effect"] == "mix"


@pytest.mark.parametrize(
    "kpi", ["abandon_rate", "avg_handle_time", "csat_score", "service_level", "contacts_offered"]
)
def test_contributions_reconcile_exactly_per_dimension(engine, kpi):
    result = engine.explain_change(kpi, "2026-01", "2026-03", top_n=50)
    for block in result["by_dimension"]:
        total = sum(s["contribution"] for s in block["segments"])
        total += block["other_segments_contribution"]
        assert total == pytest.approx(result["abs_change"], abs=1e-4)
        for s in block["segments"]:
            if s["rate_effect"] is not None:
                assert s["rate_effect"] + s["mix_effect"] == pytest.approx(
                    s["contribution"], abs=1e-5
                )


def test_pure_mix_example_matches_hand_computation(catalog):
    # Period A: queue X 10 handled @100s, queue Y 10 handled @300s -> AHT 200
    # Period B: queue X 30 handled @100s, queue Y 10 handled @300s -> AHT 150
    # Rates unchanged => rate effects 0. Midpoint AHT = 175.
    #   mix X = (0.75 - 0.50) * (100 - 175) = -18.75
    #   mix Y = (0.25 - 0.50) * (300 - 175) = -31.25   (sum = -50 = total change)
    d1, d2 = date(2026, 1, 1), date(2026, 1, 2)
    rows = []
    for day, nx in ((d1, 10), (d2, 30)):
        rows += [(f"X{day}{i}", day, "x", "voice", "emea", False, 5, 100, True, 4, False)
                 for i in range(nx)]  # fmt: skip
        rows += [(f"Y{day}{i}", day, "y", "voice", "emea", False, 5, 300, True, 4, False)
                 for i in range(10)]  # fmt: skip
    eng = AnalyticsEngine(
        catalog,
        tables={"contacts": contacts_table(rows), "staffing": staffing_table(TINY_STAFFING)},
    )
    result = eng.explain_change("avg_handle_time", "2026-01-01", "2026-01-02", ["queue"])
    assert result["abs_change"] == pytest.approx(-50)
    x, y = _segment(result, "queue", "x"), _segment(result, "queue", "y")
    assert x["rate_effect"] == pytest.approx(0) and y["rate_effect"] == pytest.approx(0)
    assert x["mix_effect"] == pytest.approx(-18.75)
    assert y["mix_effect"] == pytest.approx(-31.25)
    assert result["top_drivers"][0]["segment"] == "y"


def test_explain_validates_dimensions(engine):
    with pytest.raises(QueryValidationError):
        engine.explain_change("abandon_rate", "2026-02", "2026-03", dimensions=["contact_id"])
    with pytest.raises(QueryValidationError):
        engine.explain_change("abandon_rate", "2026-02", "2026-03", top_n=0)
