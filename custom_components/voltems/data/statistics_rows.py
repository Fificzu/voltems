"""Parsing of recorder statistics rows (pure; the queries live next to their users).

``statistics_during_period`` returns, per statistic id, rows with ``start`` (UTC timestamp,
seconds) and the requested ``change`` (kWh, None when unknown). Rows of 5-minute statistics are
summed into hours. A negative change is a counter reset: it never counts as negative energy.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, date, datetime, tzinfo
from typing import Any

type Rows = Mapping[str, Iterable[Mapping[str, Any]]]


def _hour(row: Mapping[str, Any]) -> datetime:
    start = datetime.fromtimestamp(float(row["start"]), UTC)
    return start.replace(minute=0, second=0, microsecond=0)


def counter_changes(rows: Rows, ids: Sequence[str | None]) -> dict[datetime, list[float | None]]:
    """KWh per hour for each counter in ``ids`` order; None = no change known for that hour.

    An hour with a row of any counter appears; a counter whose rows have no change stays None.
    """
    result: dict[datetime, list[float | None]] = {}
    for index, statistic_id in enumerate(ids):
        if statistic_id is None:
            continue
        for row in rows.get(statistic_id, []):
            values = result.setdefault(_hour(row), [None] * len(ids))
            change = row.get("change")
            if change is None:
                continue
            values[index] = (values[index] or 0.0) + max(0.0, float(change))
    return result


def import_export(
    rows: Rows, import_id: str, export_id: str
) -> dict[datetime, tuple[float | None, float | None]]:
    """(import, export) kWh per hour; unknown and negative changes are skipped.

    A side without any known change in an hour is None, not 0 (17.12 review): an hour with
    the import but no export statistics read as "nothing exported".
    """
    sums: dict[datetime, list[float | None]] = {}
    for index, statistic_id in enumerate((import_id, export_id)):
        for row in rows.get(statistic_id, []):
            change = row.get("change")
            entry = sums.setdefault(_hour(row), [None, None])
            if change is None or change < 0:
                continue
            entry[index] = (entry[index] or 0.0) + float(change)
    return {hour: (v[0], v[1]) for hour, v in sums.items() if v != [None, None]}


def hourly_changes(rows: Iterable[Mapping[str, Any]]) -> dict[datetime, float]:
    """Change per row start (hourly statistics); rows without a change are skipped."""
    return {
        datetime.fromtimestamp(float(row["start"]), UTC): float(row["change"])
        for row in rows
        if row.get("change") is not None
    }


def first_day(rows: Iterable[Mapping[str, Any]], tz: tzinfo) -> date | None:
    """Local day of the first row with a known change (daily statistics)."""
    for row in rows:
        if row.get("change") is not None:
            return datetime.fromtimestamp(float(row["start"]), UTC).astimezone(tz).date()
    return None
