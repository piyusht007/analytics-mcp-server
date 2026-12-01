"""Generate a seeded, synthetic contact-center dataset with known (injected) anomalies.

Two tables are written as Delta Lake tables (via delta-rs) - or Parquet with ``--format parquet``:

* ``contacts``  - one row per customer contact (~135k rows for Q1 2026)
* ``staffing``  - scheduled agents / hours per queue per day

Injected stories (the "ground truth" that ``explain_change`` should recover):

1. **Billing staffing cut** - from 2026-03-01 the billing queue is scheduled with 40% fewer
   agents. Queue pressure rises, so billing wait times and abandon rate jump.
2. **Technical-support AHT spike** - 2026-03-10..2026-03-16 a (fictional) faulty firmware
   release makes troubleshooting contacts ~60% longer; FCR drops and transfers rise.
3. **Channel mix shift** - chat share grows steadily from 25% to 45% over the quarter. Chat
   contacts are shorter, so blended AHT drifts down purely through *mix*.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

SEED = 20260101
START = date(2026, 1, 1)
END = date(2026, 3, 31)

# queue -> (weekday contacts/day, base AHT seconds, weekday agents scheduled)
QUEUES: dict[str, tuple[int, int, int]] = {
    "billing": (400, 360, 40),
    "technical_support": (350, 540, 38),
    "sales": (250, 420, 25),
    "returns": (200, 300, 20),
    "general": (300, 330, 30),
}
CHANNELS = ("voice", "chat", "email")
CHANNEL_AHT_MULTIPLIER = np.array([1.0, 0.7, 0.55])
REGIONS = ("north_america", "emea", "apac")
REGION_P = (0.5, 0.3, 0.2)
SHIFT_HOURS = 8
WEEKEND_FACTOR = 0.6

STAFFING_CUT_QUEUE = "billing"
STAFFING_CUT_START = date(2026, 3, 1)
STAFFING_CUT_FACTOR = 0.6

AHT_SPIKE_QUEUE = "technical_support"
AHT_SPIKE_START = date(2026, 3, 10)
AHT_SPIKE_END = date(2026, 3, 16)
AHT_SPIKE_FACTOR = 1.6

ANOMALIES = [
    {
        "id": "billing_staffing_cut",
        "queue": STAFFING_CUT_QUEUE,
        "start": STAFFING_CUT_START.isoformat(),
        "end": END.isoformat(),
        "effect": "scheduled agents -40% -> longer waits, abandon rate jumps",
        "kpis": ["abandon_rate", "avg_speed_of_answer", "service_level", "scheduled_agent_hours"],
    },
    {
        "id": "tech_support_aht_spike",
        "queue": AHT_SPIKE_QUEUE,
        "start": AHT_SPIKE_START.isoformat(),
        "end": AHT_SPIKE_END.isoformat(),
        "effect": "handle time x1.6, lower FCR, more transfers",
        "kpis": ["avg_handle_time", "first_contact_resolution", "transfer_rate"],
    },
    {
        "id": "chat_mix_shift",
        "dimension": "channel",
        "start": START.isoformat(),
        "end": END.isoformat(),
        "effect": "chat share 25% -> 45%; blended AHT falls via mix effect",
        "kpis": ["avg_handle_time"],
    },
]


def _days() -> list[date]:
    return [START + timedelta(days=i) for i in range((END - START).days + 1)]


def generate(seed: int = SEED) -> tuple[pa.Table, pa.Table]:
    """Return ``(contacts, staffing)`` as Arrow tables. Fully deterministic for a given seed."""
    rng = np.random.default_rng(seed)
    days = _days()
    n_days = len(days)

    parts: dict[str, list[np.ndarray]] = {
        k: []
        for k in (
            "contact_date", "queue", "channel", "region", "abandoned", "wait", "handle",
            "fcr", "csat", "csat_mask", "transferred",
        )
    }  # fmt: skip
    staffing_rows: dict[str, list] = {
        "staffing_date": [],
        "queue": [],
        "scheduled_agents": [],
        "scheduled_hours": [],
    }

    for di, day in enumerate(days):
        progress = di / (n_days - 1)
        chat_share = 0.25 + 0.20 * progress
        channel_p = (1 - chat_share - 0.10, chat_share, 0.10)
        day_factor = WEEKEND_FACTOR if day.weekday() >= 5 else 1.0
        spike = AHT_SPIKE_START <= day <= AHT_SPIKE_END

        for queue, (base_volume, base_aht, base_agents) in QUEUES.items():
            expected = base_volume * day_factor
            n = int(rng.poisson(expected))
            planned_agents = base_agents * day_factor
            agents = planned_agents * rng.normal(1.0, 0.03)
            if queue == STAFFING_CUT_QUEUE and day >= STAFFING_CUT_START:
                agents *= STAFFING_CUT_FACTOR
            agents = max(1, int(round(agents)))
            staffing_rows["staffing_date"].append(day)
            staffing_rows["queue"].append(queue)
            staffing_rows["scheduled_agents"].append(agents)
            staffing_rows["scheduled_hours"].append(agents * SHIFT_HOURS)

            # Queue pressure = demand relative to plan / supply relative to plan.
            pressure = (n / expected) / (agents / planned_agents)
            channel = rng.choice(3, size=n, p=channel_p)
            region = rng.choice(3, size=n, p=REGION_P)

            abandon_p = np.clip(0.04 * pressure**3, 0.0, 0.6) * np.where(channel == 2, 0.2, 1.0)
            abandoned = rng.random(n) < abandon_p
            wait = np.round(rng.exponential(20.0 * pressure**3, n)).astype(np.int64)

            is_spike = spike and queue == AHT_SPIKE_QUEUE
            aht_mult = AHT_SPIKE_FACTOR if is_spike else 1.0
            handle = base_aht * CHANNEL_AHT_MULTIPLIER[channel] * aht_mult
            handle = np.round(handle * rng.lognormal(0.0, 0.35, n)).astype(np.int64)
            fcr = rng.random(n) < (0.55 if is_spike else 0.72)
            transferred = rng.random(n) < (0.15 if is_spike else 0.08)
            score = 4.4 - 0.004 * wait - np.where(fcr, 0.0, 0.6) + rng.normal(0.0, 0.6, n)
            csat = np.clip(np.round(score), 1, 5).astype(np.int64)
            responded = (~abandoned) & (rng.random(n) < 0.35)

            parts["contact_date"].append(np.full(n, np.datetime64(day, "D")))
            parts["queue"].append(np.full(n, queue, dtype=object))
            parts["channel"].append(np.asarray(CHANNELS, dtype=object)[channel])
            parts["region"].append(np.asarray(REGIONS, dtype=object)[region])
            parts["abandoned"].append(abandoned)
            parts["wait"].append(wait)
            parts["handle"].append(handle)
            parts["fcr"].append(fcr)
            parts["transferred"].append(transferred)
            parts["csat"].append(csat)
            parts["csat_mask"].append(~responded)

    cat = {k: np.concatenate(v) for k, v in parts.items()}
    abandoned = cat["abandoned"]
    total = len(abandoned)
    contacts = pa.table(
        {
            "contact_id": pa.array([f"C{i:07d}" for i in range(1, total + 1)]),
            "contact_date": pa.array(cat["contact_date"].astype("datetime64[D]"), pa.date32()),
            "queue": pa.array(cat["queue"], pa.string()),
            "channel": pa.array(cat["channel"], pa.string()),
            "region": pa.array(cat["region"], pa.string()),
            "handled": pa.array(~abandoned),
            "abandoned": pa.array(abandoned),
            "wait_time_sec": pa.array(cat["wait"], pa.int64()),
            "handle_time_sec": pa.array(cat["handle"], pa.int64(), mask=abandoned),
            "resolved_first_contact": pa.array(cat["fcr"], pa.bool_(), mask=abandoned),
            "csat": pa.array(cat["csat"], pa.int64(), mask=cat["csat_mask"]),
            "transferred": pa.array(cat["transferred"], pa.bool_(), mask=abandoned),
        }
    )
    staffing = pa.table(
        {
            "staffing_date": pa.array(staffing_rows["staffing_date"], pa.date32()),
            "queue": pa.array(staffing_rows["queue"], pa.string()),
            "scheduled_agents": pa.array(staffing_rows["scheduled_agents"], pa.int64()),
            "scheduled_hours": pa.array(staffing_rows["scheduled_hours"], pa.int64()),
        }
    )
    return contacts, staffing


def write_dataset(out_dir: str | Path, fmt: str = "delta", seed: int = SEED) -> Path:
    """Generate the dataset and write it to ``out_dir`` as Delta (default) or Parquet."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    contacts, staffing = generate(seed)
    for name, table in (("contacts", contacts), ("staffing", staffing)):
        if fmt == "delta":
            from deltalake import write_deltalake

            write_deltalake(str(out / name), table, mode="overwrite")
        elif fmt == "parquet":
            pq.write_table(table, out / f"{name}.parquet")
        else:
            raise ValueError(f"unknown format {fmt!r}")
    (out / "_anomalies.json").write_text(json.dumps(ANOMALIES, indent=2), encoding="utf-8")
    return out


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default="data", help="output directory (default: ./data)")
    parser.add_argument("--format", choices=["delta", "parquet"], default="delta")
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args(argv)
    out = write_dataset(args.out, args.format, args.seed)
    print(f"wrote synthetic dataset ({args.format}) to {out.resolve()}", file=sys.stderr)


if __name__ == "__main__":
    main()
