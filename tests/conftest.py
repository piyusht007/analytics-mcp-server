from __future__ import annotations

from datetime import date

import pyarrow as pa
import pytest

from analytics_mcp import AnalyticsEngine, Catalog
from analytics_mcp.data.generate import write_dataset


@pytest.fixture(scope="session")
def catalog() -> Catalog:
    return Catalog.load()


@pytest.fixture(scope="session")
def data_dir(tmp_path_factory: pytest.TempPathFactory):
    """The full synthetic dataset, written as Delta tables (seeded => deterministic)."""
    return write_dataset(tmp_path_factory.mktemp("data"), fmt="delta")


@pytest.fixture(scope="session")
def engine(catalog: Catalog, data_dir) -> AnalyticsEngine:
    return AnalyticsEngine(catalog, data_dir)


D1, D2 = date(2026, 1, 1), date(2026, 1, 2)

# Six hand-written contacts. Expected KPI values are worked out by hand in test_kpi_correctness.
TINY_CONTACTS = [
    # id, date, queue, channel, region, abandoned, wait, handle, fcr, csat, transferred
    ("C1", D1, "billing", "voice", "emea", False, 10, 300, True, 5, False),
    ("C2", D1, "billing", "chat", "emea", False, 40, 200, False, 3, True),
    ("C3", D1, "sales", "voice", "apac", True, 90, None, None, None, None),
    ("C4", D2, "sales", "voice", "apac", False, 20, 400, True, None, False),
    ("C5", D2, "billing", "voice", "emea", False, 25, 100, True, 4, False),
    ("C6", D2, "sales", "chat", "apac", True, 60, None, None, None, None),
]
TINY_STAFFING = [
    (D1, "billing", 10, 80),
    (D1, "sales", 5, 40),
    (D2, "billing", 10, 80),
    (D2, "sales", 6, 48),
]


def contacts_table(rows) -> pa.Table:
    cols = list(zip(*rows, strict=True))
    return pa.table(
        {
            "contact_id": pa.array(cols[0], pa.string()),
            "contact_date": pa.array(cols[1], pa.date32()),
            "queue": pa.array(cols[2], pa.string()),
            "channel": pa.array(cols[3], pa.string()),
            "region": pa.array(cols[4], pa.string()),
            "handled": pa.array([not a for a in cols[5]], pa.bool_()),
            "abandoned": pa.array(cols[5], pa.bool_()),
            "wait_time_sec": pa.array(cols[6], pa.int64()),
            "handle_time_sec": pa.array(cols[7], pa.int64()),
            "resolved_first_contact": pa.array(cols[8], pa.bool_()),
            "csat": pa.array(cols[9], pa.int64()),
            "transferred": pa.array(cols[10], pa.bool_()),
        }
    )


def staffing_table(rows) -> pa.Table:
    cols = list(zip(*rows, strict=True))
    return pa.table(
        {
            "staffing_date": pa.array(cols[0], pa.date32()),
            "queue": pa.array(cols[1], pa.string()),
            "scheduled_agents": pa.array(cols[2], pa.int64()),
            "scheduled_hours": pa.array(cols[3], pa.int64()),
        }
    )


@pytest.fixture()
def tiny_engine(catalog: Catalog) -> AnalyticsEngine:
    return AnalyticsEngine(
        catalog,
        tables={
            "contacts": contacts_table(TINY_CONTACTS),
            "staffing": staffing_table(TINY_STAFFING),
        },
    )
