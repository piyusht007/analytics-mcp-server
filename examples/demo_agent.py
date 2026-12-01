"""Scripted demo: a deterministic "analyst agent" investigates metric changes over MCP.

The agent below stands in for an LLM so the demo is reproducible and needs no API key: its
policy is fixed (match KPI -> compare -> explain -> drill into the top driver -> check related
KPIs), but every number it reports comes from real MCP tool calls against the server, which is
launched as a subprocess over stdio exactly as Claude Desktop / VS Code would launch it.

    python examples/demo_agent.py                 # uses ./data (generated if missing)
    python examples/demo_agent.py --in-process    # skip the subprocess, same tools
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from calendar import month_name
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import yaml
from mcp import Client, StdioServerParameters

QUESTIONS = [
    "Why did our abandon rate get so much worse in March compared with February?",
    "Average handle time jumped in the week of March 10 - what happened?",
]
GRAIN_WORD = {"day": "daily", "week": "weekly"}
MONTHS = {name.lower(): i for i, name in enumerate(month_name) if name}


def _fmt_args(args: dict[str, Any]) -> str:
    return ", ".join(f"{k}={json.dumps(v)}" for k, v in args.items())


class ScriptedAnalystAgent:
    """A deterministic tool-using policy - a stand-in for the LLM in a real MCP client."""

    def __init__(self, client: Client) -> None:
        self.client = client

    async def call(self, tool: str, **args: Any) -> dict[str, Any]:
        result = await self.client.call_tool(tool, args)
        if result.is_error:
            raise RuntimeError(f"{tool} failed: {result.content[0].text}")
        data = result.structured_content or json.loads(result.content[0].text)
        print(f"  TOOL  {tool}({_fmt_args(args)})")
        print(f"        -> {self._summarize(tool, data)}")
        return data

    @staticmethod
    def _summarize(tool: str, data: dict[str, Any]) -> str:
        if tool == "list_kpis":
            cov = data["data_coverage"]["contacts"]
            return f"{len(data['kpis'])} KPIs, data {cov['start']}..{cov['end']}"
        if tool == "describe_kpi":
            return f"{data['label']}; related: {', '.join(data['related_kpis']) or '-'}"
        if tool in ("compare_periods",):
            return data["summary"]
        if tool == "explain_change":
            drivers = "; ".join(
                f"{d['dimension']}={d['segment']} {d['contribution']:+.4g} ({d['dominant_effect']})"
                for d in data["top_drivers"][:3]
            )
            return f"top drivers: {drivers}"
        if tool == "query_kpi":
            return ", ".join(
                f"{r.get('week') or r.get('day') or ''} {r['formatted']}".strip()
                for r in data["rows"]
            )
        return str(data)[:120]

    # -------------------------------------------------------------- "reasoning"
    @staticmethod
    def pick_kpi(question: str, kpis: list[dict[str, Any]], catalog: dict[str, Any]) -> str:
        q = question.lower()
        synonyms = {k["name"]: k.get("synonyms", []) for k in catalog["kpis"]}
        matches = [
            (len(term), kpi["name"])
            for kpi in kpis
            for term in [
                kpi["name"].replace("_", " "),
                kpi["label"].lower(),
                *synonyms[kpi["name"]],
            ]
            if term in q
        ]
        if not matches:
            raise ValueError("could not match a KPI")
        return max(matches)[1]

    @staticmethod
    def pick_periods(question: str, year: int) -> tuple[str, str]:
        q = question.lower()
        week = re.search(r"week of (" + "|".join(MONTHS) + r") (\d{1,2})", q)
        if week:
            start = date(year, MONTHS[week.group(1)], int(week.group(2)))
            before = start - timedelta(days=7)
            return (
                f"{before}/{before + timedelta(days=6)}",
                f"{start}/{start + timedelta(days=6)}",
            )
        found = sorted({MONTHS[m] for m in re.findall("|".join(MONTHS), q)})
        if len(found) != 2:
            raise ValueError("need two months or 'week of <month> <day>'")
        return f"{year}-{found[0]:02d}", f"{year}-{found[1]:02d}"

    async def answer(self, question: str, catalog: dict[str, Any]) -> str:
        print(f"\nUSER  {question}\n")
        listing = await self.call("list_kpis")
        kpi = self.pick_kpi(question, listing["kpis"], catalog)
        year = int(listing["data_coverage"]["contacts"]["end"][:4])
        period_a, period_b = self.pick_periods(question, year)

        cmp = await self.call("compare_periods", kpi=kpi, period_a=period_a, period_b=period_b)
        why = await self.call("explain_change", kpi=kpi, period_a=period_a, period_b=period_b)
        top = why["top_drivers"][0]
        seg_filter = {top["dimension"]: [top["segment"]]}

        start = cmp["period_a"]["start"]
        end = cmp["period_b"]["end"]
        grain = "week" if (date.fromisoformat(end) - date.fromisoformat(start)).days > 21 else "day"
        trend = await self.call(
            "query_kpi", kpi=kpi, start=start, end=end, group_by=[grain], filters=seg_filter
        )

        definition = await self.call("describe_kpi", kpi=kpi)
        evidence = []
        for related in definition["related_kpis"]:
            rel_def = next(k for k in listing["kpis"] if k["name"] == related)
            if top["dimension"] not in rel_def["dimensions"]:
                continue
            rel = await self.call(
                "compare_periods",
                kpi=related,
                period_a=period_a,
                period_b=period_b,
                filters=seg_filter,
            )
            if rel["pct_change"] is not None and abs(rel["pct_change"]) >= 0.15:
                evidence.append(rel["summary"])

        peak = max(trend["rows"], key=lambda r: r["value"] or 0)
        lines = [
            why["narrative"],
            f"Within {top['dimension']}={top['segment']}, the {GRAIN_WORD[grain]} series peaks "
            f"at {peak['formatted']} ({peak[grain]}).",
        ]
        if evidence:
            lines.append(
                f"Related KPIs for {top['segment']} moved materially: " + "; ".join(evidence) + "."
            )
        else:
            lines.append(f"No related KPI for {top['segment']} moved more than 15%.")
        second = next(
            (d for d in why["top_drivers"][1:] if d["dimension"] != top["dimension"]), None
        )
        if second:
            lines.append(
                f"The next-largest driver in another dimension ({second['dimension']}="
                f"{second['segment']}) overlaps with this one - contributions are computed per "
                "dimension, so they are alternative views of the same change, not extra causes."
            )
        lines.append(
            f"Suggested next step: review {top['segment']} {top['dimension']} operations for "
            f"{cmp['period_b']['start']}..{cmp['period_b']['end']}."
        )
        answer = " ".join(lines)
        print(f"\nAGENT {answer}\n")
        return answer


async def run(data_dir: Path, in_process: bool) -> list[str]:
    if in_process:
        from analytics_mcp.server import build_engine, create_server

        target: Any = create_server(build_engine(data_dir))
    else:
        target = StdioServerParameters(
            command=sys.executable,
            args=["-m", "analytics_mcp.server", "--data-dir", str(data_dir)],
            env={**os.environ, "PYTHONUNBUFFERED": "1"},
        )
    async with Client(target) as client:
        print(f"connected to MCP server: {client.server_info.name if client.server_info else '?'}")
        resource = await client.read_resource("catalog://kpis")
        catalog = yaml.safe_load(resource.contents[0].text)
        agent = ScriptedAnalystAgent(client)
        return [await agent.answer(q, catalog) for q in QUESTIONS]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", default="data")
    parser.add_argument("--in-process", action="store_true")
    args = parser.parse_args()
    data_dir = Path(args.data_dir).resolve()
    if not data_dir.exists():
        from analytics_mcp.data.generate import write_dataset

        write_dataset(data_dir)
        print(f"generated synthetic dataset in {data_dir}")
    asyncio.run(run(data_dir, args.in_process))


if __name__ == "__main__":
    main()
