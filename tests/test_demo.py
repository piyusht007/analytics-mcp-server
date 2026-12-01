"""The scripted demo agent must reach the right conclusions using only MCP tool calls."""

from __future__ import annotations

import importlib.util
from pathlib import Path

DEMO = Path(__file__).resolve().parents[1] / "examples" / "demo_agent.py"


def _load_demo():
    spec = importlib.util.spec_from_file_location("demo_agent", DEMO)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def test_demo_agent_explains_both_anomalies(data_dir, capsys):
    demo = _load_demo()
    abandon_answer, aht_answer = await demo.run(Path(data_dir), in_process=True)

    assert "queue=billing" in abandon_answer
    assert "Scheduled agent hours decreased" in abandon_answer
    assert "queue=technical_support" in aht_answer
    assert "First contact resolution (FCR) worsened" in aht_answer
    assert "TOOL  explain_change" in capsys.readouterr().out


def test_period_parsing():
    demo = _load_demo()
    agent = demo.ScriptedAnalystAgent
    assert agent.pick_periods("march compared with february", 2026) == ("2026-02", "2026-03")
    assert agent.pick_periods("in the week of March 10", 2026) == (
        "2026-03-03/2026-03-09",
        "2026-03-10/2026-03-16",
    )
