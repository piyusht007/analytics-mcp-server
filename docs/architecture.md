# Architecture and design

This page is the deep dive behind the [README](../README.md): the full MCP surface,
how the KPI catalog is written, the SQL the server generates, the maths behind
`explain_change`, and the reasons for the main design choices.

## Components

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="diagrams/big-picture-dark.svg">
  <img src="diagrams/big-picture.svg" alt="An analyst asks an AI agent; the agent calls MCP tools; the server validates and compiles SQL from a YAML catalog; DuckDB runs it over Arrow tables loaded from Delta Lake" width="100%">
</picture>

| Module | Role |
|---|---|
| [`server.py`](../src/analytics_mcp/server.py) | MCP server (Python SDK `MCPServer`, stdio): tools, resource, prompt. Turns validation errors into MCP tool errors |
| [`semantic.py`](../src/analytics_mcp/semantic.py) | Loads and validates the YAML catalog; compiles safe, parameterised SQL |
| [`engine.py`](../src/analytics_mcp/engine.py) | Locked-down DuckDB connection, `query_kpi`, `compare_periods`, `explain_change` |
| [`periods.py`](../src/analytics_mcp/periods.py) | Parses `2026-03`, `2026-03-03/2026-03-09`, `2026-03-03..2026-03-09` or a single day |
| [`catalog/kpis.yaml`](../src/analytics_mcp/catalog/kpis.yaml) | The semantic layer: every KPI defined once |
| [`data/generate.py`](../src/analytics_mcp/data/generate.py) | Seeded synthetic dataset with injected, known anomalies |

## MCP surface

| Kind | Name | Arguments | What it returns |
|---|---|---|---|
| Tool | `list_kpis` | – | All KPIs (unit, good direction, dimensions) and the date range the data covers |
| Tool | `describe_kpi` | `kpi` | Full definition: description, SQL numerator/denominator, grain, dimensions, synonyms, `related_kpis` |
| Tool | `query_kpi` | `kpi, start, end, group_by?, filters?` | Rows of `value / numerator / denominator`, grouped by dimensions and/or `day`·`week`·`month`, plus the SQL and its parameters |
| Tool | `compare_periods` | `kpi, period_a, period_b, filters?` | Both values, absolute and % change, and **improved / worsened** based on the KPI's good direction |
| Tool | `explain_change` | `kpi, period_a, period_b, dimensions?, filters?, top_n?` | Contribution analysis for each dimension (rate effect + mix effect), ranked `top_drivers`, and a narrative |
| Resource | `catalog://kpis` | – | The KPI catalog YAML |
| Prompt | `explain_metric_change` | `kpi, period_a, period_b` | A ready-made investigation workflow for the client |

All tools are annotated `readOnlyHint` / `idempotentHint`. Invalid input (an unknown
KPI, a dimension that isn't allowed, a bad date) comes back as an MCP tool error with a
readable message that lists the allowed values, so the agent can correct itself and retry.

## The semantic layer: a KPI catalog

Each KPI is defined **once**, in [`catalog/kpis.yaml`](../src/analytics_mcp/catalog/kpis.yaml):

```yaml
dimensions:
  queue:   { column: queue,   description: Routing queue / line of business. }
  channel: { column: channel, description: Contact channel (voice, chat, email). }

sources:
  contacts:
    table: contacts
    date_column: contact_date
    columns: [contact_id, contact_date, queue, channel, region, handled, abandoned,
              wait_time_sec, handle_time_sec, resolved_first_contact, csat, transferred]
    dimensions: [queue, channel, region]

kpis:
  - name: avg_handle_time
    label: Average handle time (AHT)
    description: Mean agent handle time (talk + hold + wrap-up) per handled contact, in seconds.
    type: ratio                       # ratio KPIs decompose into rate + mix effects
    numerator: SUM(handle_time_sec) FILTER (WHERE handled)
    denominator: COUNT(*) FILTER (WHERE handled)
    unit: seconds                     # ratio | seconds | count | hours | score
    good_direction: down              # up | down | neutral
    grain: day                        # finest time grain; week/month roll-ups allowed
    source: contacts
    synonyms: [aht, handle time]      # helps agents map natural language to KPIs
    related_kpis: [first_contact_resolution, transfer_rate, contacts_offered]
```

Included KPIs: `contacts_offered`, `abandon_rate`, `avg_handle_time`,
`avg_speed_of_answer`, `service_level`, `first_contact_resolution`, `transfer_rate`,
`csat_score`, and `scheduled_agent_hours` (from the separate `staffing` table).
Point `--catalog` (or `ANALYTICS_MCP_CATALOG`) at your own file to use your own KPIs.

## The SQL the server generates

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="diagrams/one-tool-call-dark.svg">
  <img src="diagrams/one-tool-call.svg" alt="Five steps of one tool call: the agent calls query_kpi, the server checks it against the catalog, compiles SQL with bound parameters, runs it in a sandboxed DuckDB and returns JSON with the SQL" width="100%">
</picture>

For `query_kpi("abandon_rate", "2026-03-01", "2026-03-31", group_by=["week"], filters={"queue": ["billing"]})`:

```sql
SELECT CAST(date_trunc('week', "contact_date") AS DATE) AS "week",
       CAST(COUNT(*) FILTER (WHERE abandoned) AS DOUBLE) AS numerator,
       CAST(COUNT(*) AS DOUBLE) AS denominator,
       CAST(COUNT(*) FILTER (WHERE abandoned) AS DOUBLE) / NULLIF(CAST(COUNT(*) AS DOUBLE), 0) AS value
FROM "contacts"
WHERE "contact_date" >= ?
  AND "contact_date" <= ?
  AND "queue" IN (?)
GROUP BY 1
ORDER BY 1
-- params: ['2026-03-01', '2026-03-31', 'billing']
```

## How `explain_change` works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="diagrams/rate-vs-mix-dark.svg">
  <img src="diagrams/rate-vs-mix.svg" alt="Two bar charts: abandon rate Feb to Mar by queue is almost entirely a billing rate effect; AHT Jan to Feb by channel is mostly mix effect from chat growth" width="100%">
</picture>

For a ratio KPI, the overall value is a weighted average of segment values:
$R = \sum_i w_i r_i$, where $w_i$ is segment $i$'s share of the denominator (for example
its share of handled contacts) and $r_i$ is the segment's own value. The change for each
segment splits **exactly** into two parts using midpoint weights:

| Effect | Formula | Meaning |
|---|---|---|
| **Rate effect** | $\bar w_i\,(r_{i,b}-r_{i,a})$ | The segment itself got better or worse |
| **Mix effect** | $(w_{i,b}-w_{i,a})\,(\bar r_i-\bar R)$ | The segment's share of volume changed. This only matters if the segment differs from the average |

Within each dimension, rate + mix summed over all segments equals $R_b - R_a$ exactly,
with no residual; the tests check this. Drivers are ranked by $|contribution|$, and
dimensions are ranked by how much of the change their top segment explains.
Contributions are computed **per dimension**: `queue=billing` and `channel=voice` can both
look large because they are different views of the same change, so they should not be
added together. The tool's response says this explicitly. Additive KPIs (counts, hours)
use the simpler rule *contribution = segment change*.

## Safety

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="diagrams/safety-layers-dark.svg">
  <img src="diagrams/safety-layers.svg" alt="Four safety layers: catalog validation, no interpolation of caller input, sandboxed DuckDB, read-only tools" width="100%">
</picture>

1. **Catalog validation at load time.** Identifiers must match `^[a-z][a-z0-9_]*$`.
   Every SQL expression is tokenised and may contain only declared source columns and a
   short allow-list of keywords (`SUM`, `COUNT`, `FILTER`, `CASE`, …). Sub-queries, table
   functions such as `read_csv`, `;`, comments and quoted identifiers are rejected.
2. **Caller input is never interpolated.** KPI names, `group_by` entries and filter keys
   must exactly match catalog entries. Filter values and dates are always bound
   parameters. Filter lists are capped, and results are capped at 5,000 rows.
3. **Sandboxed engine.** Each server process uses a private in-memory DuckDB with
   `enable_external_access=false` and `lock_configuration=true`, so even a hostile
   expression couldn't read files, reach the network, load extensions or change settings.
4. **Read-only by construction.** There are no write tools, and every tool is annotated
   as read-only and idempotent.

## Design decisions

**A semantic layer instead of text-to-SQL.** The agent chooses *which* KPI to query and
*how to slice it*. It never decides *how the KPI is computed*. Metric definitions live in
one code-reviewed YAML file, so "AHT" means the same thing in a BI tool, in a notebook and
in the agent's answer. This also keeps the tool schema small and easy for a model to use
correctly.

**Delta → Arrow → DuckDB.** delta-rs reads the Delta table (it handles the transaction
log, so readers see a consistent snapshot) into Arrow, and DuckDB queries the Arrow data
without copying it. This avoids DuckDB's `delta` extension, which would have to be
downloaded at runtime and would conflict with external access being disabled. Parquet
works the same way, and the tests check that both formats give identical results.

**Exact, explainable maths.** The midpoint shift-share decomposition reconciles to the
total change with no residual, and it separates the two effects analysts most often
confuse (rate vs mix). Every result also carries `numerator`, `denominator` and the SQL.

**Agent-friendly ergonomics.** `list_kpis` reports data coverage, so the agent doesn't
ask about periods that have no data. `synonyms` map natural language to KPI names.
`related_kpis` suggests where to look next (abandon rate → staffing). Error messages list
the allowed values. Periods accept short forms like `2026-03`.

**stdout is the protocol.** Over stdio, stdout carries JSON-RPC, so all logging goes to
stderr.
