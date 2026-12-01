"""Period parsing and human-friendly formatting helpers."""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from .semantic import QueryValidationError

MAX_PERIOD_DAYS = 3660
_MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")


def parse_date(value: Any, what: str = "date") -> date:
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        raise QueryValidationError(f"{what} must be an ISO date string (YYYY-MM-DD)")
    try:
        return date.fromisoformat(value.strip())
    except ValueError as exc:
        raise QueryValidationError(f"{what} {value!r} is not an ISO date (YYYY-MM-DD)") from exc


@dataclass(frozen=True)
class Period:
    start: date
    end: date

    def __post_init__(self) -> None:
        if self.start > self.end:
            raise QueryValidationError(f"period start {self.start} is after end {self.end}")
        if (self.end - self.start).days > MAX_PERIOD_DAYS:
            raise QueryValidationError("period is longer than 10 years")

    @classmethod
    def parse(cls, value: Any) -> Period:
        """Accept ``YYYY-MM-DD/YYYY-MM-DD``, ``YYYY-MM-DD..YYYY-MM-DD``, ``YYYY-MM`` (a whole
        month), a single ``YYYY-MM-DD`` (one day) or ``{"start": ..., "end": ...}``."""
        if isinstance(value, Period):
            return value
        if isinstance(value, dict):
            return cls(parse_date(value.get("start"), "start"), parse_date(value.get("end"), "end"))
        if not isinstance(value, str):
            raise QueryValidationError("period must be a string like '2026-02-01/2026-02-28'")
        text = value.strip()
        month = _MONTH_RE.match(text)
        if month:
            year, mon = int(month.group(1)), int(month.group(2))
            if not 1 <= mon <= 12:
                raise QueryValidationError(f"invalid month in period {value!r}")
            return cls(date(year, mon, 1), date(year, mon, calendar.monthrange(year, mon)[1]))
        for sep in ("..", "/"):
            if sep in text:
                start, end = text.split(sep, 1)
                return cls(parse_date(start, "period start"), parse_date(end, "period end"))
        day = parse_date(text, "period")
        return cls(day, day)

    def to_dict(self) -> dict[str, str]:
        return {"start": self.start.isoformat(), "end": self.end.isoformat()}

    def __str__(self) -> str:
        return f"{self.start.isoformat()}..{self.end.isoformat()}"


def format_value(unit: str, value: float | None) -> str:
    if value is None:
        return "n/a"
    if unit == "ratio":
        return f"{value * 100:.1f}%"
    if unit == "seconds":
        return f"{value:.0f}s"
    if unit == "count":
        return f"{value:,.0f}"
    if unit == "hours":
        return f"{value:,.0f}h"
    return f"{value:.2f}"


def format_delta(unit: str, delta: float | None) -> str:
    if delta is None:
        return "n/a"
    if unit == "ratio":
        return f"{delta * 100:+.1f} pp"
    if unit == "seconds":
        return f"{delta:+.0f}s"
    if unit in ("count", "hours"):
        return f"{delta:+,.0f}"
    return f"{delta:+.2f}"
