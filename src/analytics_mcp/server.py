"""MCP server exposing the KPI semantic layer as tools an agent can call.

Run over stdio (what Claude Desktop / VS Code / Copilot expect)::

    analytics-mcp --data-dir ./data          # or: python -m analytics_mcp.server

Configuration via flags or environment variables:

* ``ANALYTICS_MCP_DATA_DIR`` - directory containing the ``contacts`` and ``staffing`` tables
  (Delta or Parquet). If it does not exist, the synthetic demo dataset is generated there.
* ``ANALYTICS_MCP_CATALOG``  - path to a KPI catalog YAML (defaults to the bundled catalog).
"""

from __future__ import annotations

import argparse
import contextlib
import logging
import os
import sys
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from .engine import AnalyticsEngine
from .semantic import Catalog, QueryValidationError

log = logging.getLogger("analytics_mcp")

INSTRUCTIONS = """\
Contact-center analytics over a governed KPI catalog. You cannot run SQL; use the tools.
Workflow for "why did X change?": list_kpis -> compare_periods -> explain_change ->
query_kpi with filters on the top driver (and check the KPI's related_kpis) -> answer,
citing numbers. Periods: 'YYYY-MM' (month), 'YYYY-MM-DD/YYYY-MM-DD', or a single day.
Ratio KPIs are fractions (0.05 = 5%). Contributions in explain_change are per dimension
and sum to the total change within each dimension (not across dimensions)."""

READ_ONLY = ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=False)

Filters = dict[str, list[str] | str] | None


@contextlib.contextmanager
def _caller_errors():
    """Surface validation errors to the agent verbatim so it can correct its call."""
    try:
        yield
    except QueryValidationError as exc:
        raise ToolError(str(exc)) from exc


def create_server(engine: AnalyticsEngine) -> MCPServer:
    """Build the MCP server around an engine (injectable for tests)."""
    server = MCPServer("analytics-mcp", instructions=INSTRUCTIONS, version="0.1.0")

    @server.tool(annotations=READ_ONLY)
    def list_kpis() -> dict[str, Any]:
        """List every KPI in the catalog with unit, good direction, dimensions and the date
        range the data covers. Call this first."""
        return engine.list_kpis()

    @server.tool(annotations=READ_ONLY)
    def describe_kpi(kpi: str) -> dict[str, Any]:
        """Full definition of one KPI: business description, SQL numerator/denominator,
        grain, allowed dimensions and time grains, synonyms and related KPIs."""
        with _caller_errors():
            return engine.describe_kpi(kpi)

    @server.tool(annotations=READ_ONLY)
    def query_kpi(
        kpi: str,
        start: str,
        end: str,
        group_by: list[str] | None = None,
        filters: Filters = None,
    ) -> dict[str, Any]:
        """Compute a KPI for an inclusive date range (YYYY-MM-DD), optionally grouped by
        catalog dimensions and/or a time grain ('day', 'week', 'month') and filtered by
        dimension values, e.g. filters={"queue": ["billing"]}. Returns rows plus the
        generated SQL for transparency."""
        with _caller_errors():
            return engine.query_kpi(kpi, start, end, group_by, filters)

    @server.tool(annotations=READ_ONLY)
    def compare_periods(
        kpi: str, period_a: str, period_b: str, filters: Filters = None
    ) -> dict[str, Any]:
        """Compare a KPI between a baseline period_a and a comparison period_b. Periods are
        'YYYY-MM', 'YYYY-MM-DD/YYYY-MM-DD' or a single day. Says whether the change is an
        improvement given the KPI's good direction."""
        with _caller_errors():
            return engine.compare_periods(kpi, period_a, period_b, filters)

    @server.tool(annotations=READ_ONLY)
    def explain_change(
        kpi: str,
        period_a: str,
        period_b: str,
        dimensions: list[str] | None = None,
        filters: Filters = None,
        top_n: int = 5,
    ) -> dict[str, Any]:
        """Explain why a KPI changed between period_a and period_b. Runs a contribution
        (shift-share) analysis for each dimension, splitting every segment's contribution
        into a rate effect (the segment got better/worse) and a mix effect (its share of
        volume shifted). Returns ranked top_drivers, per-dimension breakdowns and a narrative."""
        with _caller_errors():
            return engine.explain_change(kpi, period_a, period_b, dimensions, filters, top_n)

    @server.resource(
        "catalog://kpis",
        name="kpi-catalog",
        description="The governed KPI catalog (YAML): definitions, SQL, dimensions.",
        mime_type="application/yaml",
    )
    def kpi_catalog() -> str:
        return engine.catalog.raw_yaml

    @server.prompt()
    def explain_metric_change(kpi: str, period_a: str, period_b: str) -> str:
        """Prompt template: investigate why a KPI moved between two periods."""
        return (
            f"Investigate why the KPI '{kpi}' changed between {period_a} and {period_b}. "
            "Use compare_periods, then explain_change, then drill into the top driver with "
            "query_kpi (filters + week/day grain) and check related KPIs from describe_kpi. "
            "Answer with the size of the change, the main drivers (rate vs mix), the evidence, "
            "and one suggested next step."
        )

    return server


def build_engine(
    data_dir: str | Path | None = None, catalog: str | Path | None = None
) -> AnalyticsEngine:
    data_path = Path(data_dir or os.environ.get("ANALYTICS_MCP_DATA_DIR") or "data")
    catalog_path = catalog or os.environ.get("ANALYTICS_MCP_CATALOG")
    if not data_path.exists():
        from .data.generate import write_dataset

        log.warning("data dir %s not found - generating synthetic dataset", data_path)
        write_dataset(data_path)
    return AnalyticsEngine(Catalog.load(catalog_path), data_path)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Analytics MCP server (stdio)")
    parser.add_argument("--data-dir", help="dataset directory (env ANALYTICS_MCP_DATA_DIR)")
    parser.add_argument("--catalog", help="KPI catalog YAML (env ANALYTICS_MCP_CATALOG)")
    args = parser.parse_args(argv)
    # stdout is the MCP protocol channel - all logging goes to stderr.
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(message)s")
    engine = build_engine(args.data_dir, args.catalog)
    create_server(engine).run("stdio")


if __name__ == "__main__":
    main()
