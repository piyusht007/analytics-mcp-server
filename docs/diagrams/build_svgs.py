"""Build the README diagrams as hand-laid-out SVG (light + dark variants).

Run from the repo root:  python docs/diagrams/build_svgs.py
Numbers in the worked-example diagrams come from the seeded synthetic dataset
(`analytics-mcp-generate`) and `python examples/demo_agent.py`.
"""

from __future__ import annotations

from pathlib import Path
from xml.sax.saxutils import escape

OUT = Path(__file__).parent

SANS = (
    "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'Noto Sans', Helvetica, Arial, "
    "sans-serif, 'Apple Color Emoji', 'Segoe UI Emoji'"
)
MONO = "ui-monospace, SFMono-Regular, 'SF Mono', Menlo, Consolas, 'Liberation Mono', monospace"

THEMES = {
    "light": {
        "bg": "#ffffff",
        "border": "#d0d7de",
        "fg": "#1f2328",
        "muted": "#59636e",
        "card": "#ffffff",
        "stroke": "#d0d7de",
        "arrow": "#59636e",
        "user": ("#f0f3f6", "#6e7781"),
        "agent": ("#ffeff7", "#bf3989"),
        "server": ("#fbefff", "#8250df"),
        "semantic": ("#e7f0fd", "#0969da"),
        "engine": ("#fff8c5", "#9a6700"),
        "lake": ("#d8f6f6", "#0b6e78"),
        "good": ("#e6f4ea", "#1a7f37"),
        "red": ("#ffebe9", "#cf222e"),
        "rate": "#0969da",
        "mix": "#bc4c00",
        "chips": {
            "llm": ("#ffeff7", "#bf3989"),
            "client": ("#d8f6f6", "#0b6e78"),
            "mcp": ("#fbefff", "#8250df"),
            "python": ("#ddf4ff", "#0969da"),
            "yaml": ("#dafbe1", "#1a7f37"),
            "duckdb": ("#fff8c5", "#7d4e00"),
            "arrow": ("#fff1e5", "#bc4c00"),
            "delta": ("#d8f6f6", "#0b6e78"),
        },
    },
    "dark": {
        "bg": "#0d1117",
        "border": "#30363d",
        "fg": "#e6edf3",
        "muted": "#9198a1",
        "card": "#0d1117",
        "stroke": "#3d444d",
        "arrow": "#9198a1",
        "user": ("#161b22", "#8b949e"),
        "agent": ("#3a0f2a", "#ff9bce"),
        "server": ("#2b1a4a", "#d2a8ff"),
        "semantic": ("#0c2140", "#58a6ff"),
        "engine": ("#2a2310", "#e3b341"),
        "lake": ("#0b3036", "#56d4dd"),
        "good": ("#0f2419", "#3fb950"),
        "red": ("#3a1418", "#ff7b72"),
        "rate": "#58a6ff",
        "mix": "#ffa657",
        "chips": {
            "llm": ("#3a0f2a", "#ff9bce"),
            "client": ("#0b3036", "#56d4dd"),
            "mcp": ("#2b1a4a", "#d2a8ff"),
            "python": ("#0c2d6b", "#79c0ff"),
            "yaml": ("#0f2d18", "#56d364"),
            "duckdb": ("#3b2f00", "#e3b341"),
            "arrow": ("#3d1d00", "#ffa657"),
            "delta": ("#0b3036", "#56d4dd"),
        },
    },
}

# Engine / tool chips: key -> (label, palette, width in px).
CHIPS = {
    "llm": ("LLM", "llm", 48),
    "client": ("MCP client", "client", 94),
    "mcp": ("MCP SDK", "mcp", 80),
    "stdio": ("JSON-RPC / stdio", "mcp", 136),
    "python": ("Python", "python", 66),
    "yaml": ("YAML catalog", "yaml", 110),
    "duckdb": ("DuckDB", "duckdb", 70),
    "arrow": ("Arrow", "arrow", 58),
    "deltars": ("delta-rs", "delta", 74),
}
LEGEND = ["llm", "client", "mcp", "python", "yaml", "duckdb", "arrow", "deltars"]


def _est(s: str, mono: bool, size: int = 13) -> float:
    """Generous text-width estimate, used only to space chips and text."""
    per = size * (0.6 if mono else 0.53)
    return sum(per * 1.4 if ord(ch) > 0x2000 else per for ch in s)


class Svg:
    def __init__(self, w: int, h: int, t: dict, title: str):
        self.w, self.h, self.t = w, h, t
        self.parts: list[str] = []
        self.title = title

    def add(self, s: str) -> None:
        self.parts.append(s)

    def rect(self, x, y, w, h, fill, stroke=None, rx=10, sw=1.5, dash=None):
        st = f' stroke="{stroke}" stroke-width="{sw}"' if stroke else ""
        da = f' stroke-dasharray="{dash}"' if dash else ""
        self.add(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}"{st}{da}/>'
        )

    def text(self, x, y, s, size=14, weight=400, fill=None, anchor="start", mono=False):
        fam = MONO if mono else SANS
        self.add(
            f'<text x="{x}" y="{y}" font-family="{escape(fam, {chr(39): "&apos;"})}" '
            f'font-size="{size}" font-weight="{weight}" fill="{fill or self.t["fg"]}" '
            f'text-anchor="{anchor}" xml:space="preserve">{escape(s)}</text>'
        )

    def lines(self, x, y, items, size=14, lh=20, anchor="start", fill=None):
        """items: str (sans) or (str, dict(mono/weight/fill/size))."""
        for i, it in enumerate(items):
            s, kw = (it, {}) if isinstance(it, str) else it
            self.text(
                x,
                y + i * lh,
                s,
                size=kw.get("size", size),
                weight=kw.get("weight", 400),
                fill=kw.get("fill", fill),
                anchor=anchor,
                mono=kw.get("mono", False),
            )

    def line(self, x1, y1, x2, y2, color=None, sw=2, dash=None, head=True):
        c = color or self.t["arrow"]
        da = f' stroke-dasharray="{dash}"' if dash else ""
        mk = ' marker-end="url(#ah)"' if head else ""
        self.add(
            f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{c}" '
            f'stroke-width="{sw}"{da}{mk}/>'
        )

    def path_arrow(self, d, color=None, dash=None):
        c = color or self.t["arrow"]
        da = f' stroke-dasharray="{dash}"' if dash else ""
        self.add(
            f'<path d="{d}" fill="none" stroke="{c}" stroke-width="2"{da} marker-end="url(#ah)"/>'
        )

    def badge(self, cx, cy, n, color, r=13):
        self.add(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{color}"/>')
        self.text(cx, cy + 5, str(n), size=14, weight=700, fill=self.t["bg"], anchor="middle")

    def header(self, title, subtitle):
        self.text(24, 38, title, size=21, weight=700)
        self.text(24, 62, subtitle, size=14, fill=self.t["muted"])

    def chip(self, x, y, key) -> float:
        """Draw a tool chip with its text baseline at y; return the right edge."""
        label, pal, w = CHIPS[key]
        fill, accent = self.t["chips"][pal]
        self.rect(x, y - 15, w, 21, fill, accent, rx=10.5, sw=1.2)
        self.text(x + w / 2, y, label, size=13, weight=700, fill=accent, anchor="middle")
        return x + w

    @staticmethod
    def _item(it):
        """'@key' -> chip, ('mono', s) -> monospace, ('bold', s), plain str -> sans."""
        if isinstance(it, str) and it.startswith("@"):
            return "chip", it[1:], CHIPS[it[1:]][2]
        kind, s = ("sans", it) if isinstance(it, str) else it
        return kind, s, _est(s, kind == "mono")

    def chain_width(self, items, gap=6) -> float:
        return sum(self._item(it)[2] for it in items) + gap * (len(items) - 1)

    def chain(self, x, y, items, gap=6, fill=None, end=None, center=None) -> float:
        """Lay out chips and text left to right; right-align at `end` or center on `center`."""
        if end is not None:
            x = end - self.chain_width(items, gap)
        if center is not None:
            x = center - self.chain_width(items, gap) / 2
        for it in items:
            kind, s, w = self._item(it)
            if kind == "chip":
                self.chip(x, y, s)
            else:
                self.text(
                    x,
                    y,
                    s,
                    size=13,
                    weight=700 if kind == "bold" else 400,
                    mono=kind == "mono",
                    fill=fill or (self.t["muted"] if s == "→" else None),
                )
            x += w + gap
        return x - gap

    def legend(self, x, y, caption="Who does the work:"):
        x = self.chain(x, y, [("bold", caption)], fill=self.t["muted"]) + 10
        for k in LEGEND:
            x = self.chip(x, y, k) + 8

    def render(self) -> str:
        t = self.t
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.w}" height="{self.h}" '
            f'viewBox="0 0 {self.w} {self.h}" role="img" aria-label="{escape(self.title)}">\n'
            f"<title>{escape(self.title)}</title>\n"
            f'<defs><marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" '
            f'markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" '
            f'fill="{t["arrow"]}"/></marker></defs>\n'
            f'<rect x="0.75" y="0.75" width="{self.w - 1.5}" height="{self.h - 1.5}" rx="14" '
            f'fill="{t["bg"]}" stroke="{t["border"]}" stroke-width="1.5"/>\n'
            + "\n".join(self.parts)
            + "\n</svg>\n"
        )


def card(s: Svg, x, y, w, h, key, title, body, size=13, lh=19):
    band, accent = s.t[key]
    s.rect(x, y, w, h, band, accent, rx=12)
    s.add(f'<rect x="{x}" y="{y}" width="{w}" height="6" rx="3" fill="{accent}"/>')
    s.text(x + w / 2, y + 32, title, size=15, weight=700, anchor="middle")
    s.lines(x + w / 2, y + 58, body, size=size, lh=lh, anchor="middle")


# --------------------------------------------------------------------------- 1
def big_picture(t: dict) -> Svg:
    s = Svg(960, 560, t, "Big picture: an AI agent answers KPI questions through an MCP server")
    s.header(
        "The big picture",
        "A question in plain words  →  governed KPI queries  →  an answer backed by real numbers",
    )
    xs, y, w, h = [20, 209, 398, 587, 776], 92, 164, 262
    cards = [
        (
            "user",
            "👤 Analyst",
            ["asks in plain words:", "“Why did abandon", "rate jump in March?”"],
            [],
        ),
        (
            "agent",
            "🤖 AI agent",
            ["plans the investigation", "and picks the tools.", "It never writes SQL."],
            [["@llm"], ["@client"]],
        ),
        (
            "server",
            "🧰 MCP server",
            ["5 read-only tools,", "1 resource, 1 prompt.", "Checks every argument."],
            [["@mcp"], ["@python"]],
        ),
        (
            "semantic",
            "📐 Semantic layer",
            ["KPI definitions live", "in one reviewed file.", "Compiles safe SQL."],
            [["@yaml"], ["@python"]],
        ),
        (
            "engine",
            "🦆 Query engine",
            ["in-memory, sandboxed:", "no files, no network,", "settings locked."],
            [["@duckdb"], ["@arrow"]],
        ),
    ]
    for i, (key, title, body, chip_rows) in enumerate(cards):
        x = xs[i]
        card(s, x, y, w, h, key, title, body)
        cy = y + h - 22 - 30 * (len(chip_rows) - 1)
        for row in chip_rows:
            s.chain(0, cy, row, center=x + w / 2)
            cy += 30
    hops = ["asks", "calls", "SQL", "runs"]
    for i, lbl in enumerate(hops):
        x1, x2 = xs[i] + w + 2, xs[i + 1] - 3
        s.line(x1, y + 140, x2, y + 140)
        s.text((x1 + x2) / 2, y + 128, lbl, size=11, fill=t["muted"], anchor="middle")
    # storage under the engine
    ly = 404
    band, accent = t["lake"]
    s.rect(587, ly, 353, 96, band, accent, rx=12)
    s.text(763, ly + 28, "🗄 Delta Lake tables", size=15, weight=700, anchor="middle")
    s.text(763, ly + 50, "contacts (~135k rows) · staffing", size=13, anchor="middle")
    s.chain(0, ly + 80, ["@deltars", "→", "@arrow", "→", "@duckdb"], center=763)
    s.line(858, ly - 2, 858, y + h + 4)
    s.text(850, ly - 18, "loaded once, zero-copy", size=12, fill=t["muted"], anchor="end")
    s.lines(
        102,
        y + h - 52,
        ["in Claude Desktop,", "VS Code, Copilot CLI…"],
        size=12,
        lh=17,
        anchor="middle",
        fill=t["muted"],
    )
    # return path
    ry = 404
    s.rect(20, ry, 543, 96, t["card"], t["stroke"], rx=12, sw=1.2, dash="5 4")
    s.path_arrow(f"M 548 {ry + 38} L 36 {ry + 38}", color=t["good"][1])
    s.text(292, ry + 26, "JSON back to the agent", size=13, weight=700, anchor="middle")
    s.text(
        292,
        ry + 62,
        "rows · value / numerator / denominator · the SQL used",
        size=13,
        anchor="middle",
        fill=t["muted"],
    )
    s.text(
        292,
        ry + 83,
        "→ the agent answers, citing real numbers",
        size=13,
        weight=700,
        anchor="middle",
        fill=t["good"][1],
    )
    s.legend(24, 536)
    return s


# --------------------------------------------------------------------------- 2
def one_call(t: dict) -> Svg:
    rows = [
        (
            "agent",
            "Agent calls a tool",
            [
                (
                    "query_kpi(kpi=“abandon_rate”, start=“2026-03-01”, end=“2026-03-31”,",
                    {"mono": True},
                ),
                ("          group_by=[“week”], filters={“queue”: [“billing”]})", {"mono": True}),
            ],
            ["@llm", "@client", "→", "@stdio"],
        ),
        (
            "server",
            "Check it against the catalog",
            [
                "KPI name, group_by and filter keys must exactly match the catalog; dates must be",
                "ISO. Anything else comes back as a readable error, so the agent can fix its call.",
            ],
            ["@mcp", "@python", "@yaml"],
        ),
        (
            "semantic",
            "Compile safe SQL",
            [
                "The SQL expressions come from the catalog, never from the caller.",
                "Every caller value (dates, filter values) is bound as a ? parameter.",
            ],
            ["@python"],
        ),
        (
            "engine",
            "Run it in a sandbox",
            [
                "A private in-memory DuckDB with external access off and configuration locked.",
                "Its tables were loaded once from Delta by delta-rs, as Arrow (no copy).",
            ],
            ["@deltars", "→", "@arrow", "→", "@duckdb"],
        ),
        (
            "good",
            "Return structured JSON",
            [
                "Rows of value / numerator / denominator, plus the SQL and its parameters,",
                "so every number can be traced back to how it was computed.",
            ],
            ["@duckdb", "→", "@mcp", "→", "@client"],
        ),
    ]
    rh, top = 98, 88
    s = Svg(960, top + rh * len(rows) + 40, t, "One tool call, step by step")
    s.header(
        "One tool call, step by step",
        "What happens between the agent asking and the numbers coming back",
    )
    for i, (key, title, body, chips) in enumerate(rows):
        y = top + i * rh
        band, accent = t[key]
        s.rect(20, y, 920, rh - 12, band, accent, rx=12)
        s.add(f'<rect x="20" y="{y}" width="6" height="{rh - 12}" rx="3" fill="{accent}"/>')
        s.badge(52, y + 26, i + 1, accent)
        s.text(76, y + 31, title, size=16, weight=700)
        s.chain(0, y + 31, chips, end=922)
        s.lines(76, y + 56, body, size=13, lh=19)
    s.legend(24, top + rh * len(rows) + 18)
    return s


# --------------------------------------------------------------------------- 3
def investigation(t: dict) -> Svg:
    steps = [
        ("list_kpis()", "9 KPIs; data covers 2026-01-01 .. 2026-03-31", None),
        (
            "compare_periods(abandon_rate, 2026-02, 2026-03)",
            "3.7% → 7.2%  (+3.5 pp, worsened)",
            "red",
        ),
        (
            "explain_change(abandon_rate, 2026-02, 2026-03)",
            "top driver: queue=billing, +3.6 pp, rate effect",
            "red",
        ),
        (
            "query_kpi(abandon_rate, by week, queue=billing)",
            "3.2–3.9% to mid-Feb → 16.8% week of Mar 2",
            "red",
        ),
        (
            "describe_kpi(abandon_rate)",
            "related: scheduled_agent_hours, avg_speed_of_answer",
            None,
        ),
        (
            "compare_periods(scheduled_agent_hours, billing)",
            "7,936 h → 5,272 h  (−34%)",
            "red",
        ),
        (
            "compare_periods(avg_speed_of_answer, billing)",
            "21 s → 95 s  (customers wait longer)",
            "red",
        ),
    ]
    rh, top = 44, 132
    h = top + 38 + rh * len(steps) + 112
    s = Svg(960, h, t, "Worked example: why did abandon rate get worse in March?")
    s.header(
        "Worked example: one question, seven tool calls",
        "Every number below comes back from a tool call; the agent never sees the raw tables",
    )
    ub, ua = t["user"]
    s.rect(20, 78, 920, 40, ub, ua, rx=10)
    s.text(36, 104, "👤", size=15)
    s.text(
        62, 104, "“Why did our abandon rate get so much worse in March than in February?”", 15, 700
    )
    s.chain(36, top + 26, ["@llm", "@client", ("bold", "TOOL CALL  (agent → MCP server)")])
    s.chain(528, top + 26, ["@mcp", "@duckdb", ("bold", "RESULT  (MCP server → agent)")])
    for i, (call, result, tone) in enumerate(steps):
        y = top + 40 + i * rh
        sb, sa = t["server"]
        s.rect(20, y, 470, rh - 8, sb, sa, rx=8, sw=1.2)
        s.text(36, y + 23, f"{i + 1}", size=13, weight=700, fill=sa)
        s.text(56, y + 23, call, size=12.5, mono=True)
        s.line(492, y + (rh - 8) / 2, 511, y + (rh - 8) / 2)
        fb, fa = t[tone] if tone else (t["card"], t["stroke"])
        s.rect(514, y, 426, rh - 8, fb, fa, rx=8, sw=1.2)
        s.text(528, y + 23, result, size=13, weight=700 if tone else 400)
    ay = top + 40 + len(steps) * rh + 6
    gb, ga = t["good"]
    s.rect(20, ay, 920, 92, gb, ga, rx=12)
    s.text(36, ay + 26, "🤖 The agent’s answer", size=15, weight=700, fill=ga)
    s.lines(
        36,
        ay + 50,
        [
            "Abandon rate rose from 3.7% to 7.2%. Almost all of it (104%) is the billing queue getting",
            "worse (a rate effect), right after billing’s scheduled agent hours were cut by about a third.",
        ],
        size=13.5,
        lh=20,
    )
    return s


# --------------------------------------------------------------------------- 4
def rate_vs_mix(t: dict) -> Svg:
    s = Svg(960, 496, t, "explain_change: rate effect versus mix effect")
    s.header(
        "How explain_change tells a rate problem from a mix problem",
        "Each segment’s contribution = rate effect (it got better or worse) + mix effect (its share moved)",
    )
    rate, mix = t["rate"], t["mix"]

    def panel(x, title, sub, rows, zero_dx, scale, unit, total):
        w = 450
        s.rect(x, 84, w, 340, t["card"], t["stroke"], rx=12, sw=1.2)
        s.text(x + 18, 112, title, size=15, weight=700)
        s.text(x + 18, 134, sub, size=13, fill=t["muted"])
        s.text(x + w - 14, 134, "total", size=12, fill=t["muted"], anchor="end")
        zero = x + zero_dx
        s.line(zero, 150, zero, 150 + 44 * len(rows) + 4, color=t["arrow"], sw=1.2, head=False)
        for i, (seg, r, m) in enumerate(rows):
            y = 156 + i * 44
            s.text(x + 18, y + 20, seg, size=13, mono=True)
            for j, (v, c) in enumerate([(r, rate), (m, mix)]):
                bw = max(abs(v) * scale, 1.5)
                bx = zero if v >= 0 else zero - bw
                s.rect(round(bx, 1), y + 4 + j * 15, round(bw, 1), 12, c, rx=2)
            s.text(x + w - 14, y + 20, f"{r + m:+.2f} {unit}", size=13, weight=700, anchor="end")
        s.text(x + 18, 150 + 44 * len(rows) + 30, total, size=13.5, weight=700)

    panel(
        20,
        "Abandon rate, Feb → Mar, by queue",
        "+3.46 pp in total: a RATE problem",
        [
            ("billing", 3.6036, -0.0056),
            ("returns", 0.0556, -0.0055),
            ("sales", -0.0115, -0.0062),
            ("tech_support", -0.0703, 0.0027),
            ("general", -0.1089, 0.0077),
        ],
        160,
        52,
        "pp",
        "→ billing itself got worse: 3.6% → 17.1%",
    )
    panel(
        490,
        "Average handle time, Jan → Feb, by channel",
        "−8.13 s in total: a MIX problem",
        [
            ("voice", -0.865, -3.695),
            ("chat", 0.606, -4.050),
            ("email", 0.012, -0.142),
        ],
        290,
        40,
        "s",
        "→ per-channel AHT barely moved; chat’s share grew",
    )
    y = 452
    s.rect(24, y - 11, 14, 12, rate, rx=2)
    s.text(44, y, "rate effect: the segment’s own value changed", size=13)
    s.rect(380, y - 11, 14, 12, mix, rx=2)
    s.text(400, y, "mix effect: the segment’s share of volume changed", size=13)
    s.text(
        24,
        y + 26,
        "Within one dimension, rate + mix over all segments adds up exactly to the total change "
        "(midpoint weights, no residual).",
        size=12.5,
        fill=t["muted"],
    )
    return s


# --------------------------------------------------------------------------- 5
def safety(t: dict) -> Svg:
    rows = [
        (
            "semantic",
            "1  The catalog is validated at load time",
            "Only declared columns and an allow-list of SQL keywords; no sub-queries, “;” or comments.",
            "rejected:  COUNT(*) FROM read_csv('C:/secrets.csv')",
            ["@python", "@yaml"],
        ),
        (
            "server",
            "2  Caller input is never pasted into SQL",
            "Names must match the catalog exactly; values and dates are always ? parameters.",
            "rejected:  group_by=[“queue; DROP TABLE contacts”]",
            ["@mcp", "@python"],
        ),
        (
            "engine",
            "3  The engine itself is sandboxed",
            "A private in-memory DuckDB with enable_external_access=false and lock_configuration.",
            "fails:     SET enable_external_access = true",
            ["@duckdb"],
        ),
        (
            "good",
            "4  Read-only by construction",
            "There are no write tools; every tool is annotated readOnlyHint and idempotentHint.",
            "results capped at 5,000 rows · filter lists capped",
            ["@mcp"],
        ),
    ]
    rh, top = 104, 84
    s = Svg(960, top + rh * len(rows) + 4, t, "Four layers of safety")
    s.header(
        "Four layers of safety",
        "Why an agent can’t make this server run arbitrary SQL, read files or change data",
    )
    for i, (key, title, desc, example, chips) in enumerate(rows):
        y = top + i * rh
        band, accent = t[key]
        s.rect(20, y, 920, rh - 14, band, accent, rx=12)
        s.add(f'<rect x="20" y="{y}" width="6" height="{rh - 14}" rx="3" fill="{accent}"/>')
        s.text(40, y + 28, title, size=16, weight=700)
        s.chain(0, y + 28, chips, end=922)
        s.text(40, y + 52, desc, size=13)
        tone = t["red"][1] if example.startswith(("rejected", "fails")) else t["muted"]
        s.text(40, y + 74, example, size=12.5, mono=True, fill=tone)
    return s


DIAGRAMS = {
    "big-picture": big_picture,
    "one-tool-call": one_call,
    "worked-example": investigation,
    "rate-vs-mix": rate_vs_mix,
    "safety-layers": safety,
}


def main() -> None:
    for name, fn in DIAGRAMS.items():
        for theme, suffix in (("light", ""), ("dark", "-dark")):
            path = OUT / f"{name}{suffix}.svg"
            path.write_text(fn(THEMES[theme]).render(), encoding="utf-8", newline="\n")
            print("wrote", path.relative_to(OUT.parent.parent))


if __name__ == "__main__":
    main()
