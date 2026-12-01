"""End-to-end over the MCP protocol (in-process client <-> server)."""

from __future__ import annotations

import pytest
import yaml
from mcp import Client

from analytics_mcp.server import create_server

EXPECTED_TOOLS = {"list_kpis", "describe_kpi", "query_kpi", "compare_periods", "explain_change"}


@pytest.fixture()
def server(engine):
    return create_server(engine)


async def test_tools_resource_and_prompt_are_registered(server):
    async with Client(server) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        assert set(tools) == EXPECTED_TOOLS
        assert all(t.annotations and t.annotations.read_only_hint for t in tools.values())
        assert "group_by" in tools["query_kpi"].input_schema["properties"]

        resource = await client.read_resource("catalog://kpis")
        catalog = yaml.safe_load(resource.contents[0].text)
        assert {k["name"] for k in catalog["kpis"]} >= {"abandon_rate", "avg_handle_time"}

        prompts = (await client.list_prompts()).prompts
        assert [p.name for p in prompts] == ["explain_metric_change"]


async def test_explain_change_over_mcp(server):
    async with Client(server) as client:
        result = await client.call_tool(
            "explain_change",
            {"kpi": "abandon_rate", "period_a": "2026-02", "period_b": "2026-03"},
        )
        assert not result.is_error
        data = result.structured_content
        assert data["top_drivers"][0]["segment"] == "billing"
        assert data["direction"] == "worsened"


async def test_validation_errors_reach_the_agent(server):
    async with Client(server) as client:
        result = await client.call_tool(
            "query_kpi",
            {
                "kpi": "abandon_rate",
                "start": "2026-01-01",
                "end": "2026-01-31",
                "group_by": ["contact_id"],
            },
        )
        assert result.is_error
        assert "allowed" in result.content[0].text
