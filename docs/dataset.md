# Synthetic dataset with known answers

`analytics-mcp-generate --out data` writes a seeded Q1-2026 contact-center dataset as
**Delta Lake tables** via `deltalake` (delta-rs). Use `--format parquet` for Parquet.

| Table | Grain | Columns (main) |
|---|---|---|
| `contacts` | one row per customer contact (~135k rows) | `contact_date, queue, channel, region, handled, abandoned, wait_time_sec, handle_time_sec, resolved_first_contact, csat, transferred` |
| `staffing` | queue × day | `staffing_date, queue, scheduled_agents, scheduled_hours` |

There are 5 queues (`billing`, `technical_support`, `sales`, `returns`, `general`),
3 channels (`voice`, `chat`, `email`) and 3 regions (`north_america`, `emea`, `apac`).
Waiting times and abandonment are driven by a simple queue-pressure model
(contacts per scheduled agent), so a staffing change shows up in the KPIs the way it
would in a real contact center.

## Injected stories

Three stories are injected on purpose, so "explain the change" has a ground truth to
check against:

| Story | Injected effect | What `explain_change` should find |
|---|---|---|
| Billing staffing cut | From 2026-03-01, billing scheduled agents −40% → queue pressure ↑ → waits and abandonment ↑ | `abandon_rate` Feb→Mar: **queue=billing, rate effect, ~100% of the change**. The related KPI `scheduled_agent_hours` shows the cut |
| Faulty-release AHT spike | 2026-03-10..16, technical_support handle time ×1.6, FCR ↓, transfers ↑ | `avg_handle_time` week-over-week: **queue=technical_support, rate effect** |
| Chat channel growth | Chat share goes from 25% to 45% over the quarter. Chat contacts are shorter | `avg_handle_time` Jan→Feb improves mainly through the **channel mix effect** |

The ground truth is also written to `data/_anomalies.json` for humans to check against.
Neither the server nor the demo agent reads it; the tests assert the same stories
independently.

All data is synthetic. Names of queues, channels and regions are generic.
