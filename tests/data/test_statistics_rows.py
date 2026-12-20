"""Parsing of recorder statistics rows: hours, unknown changes, counter resets."""

from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from custom_components.voltems.data.statistics_rows import (
    counter_changes,
    first_day,
    hourly_changes,
    import_export,
)

H10 = datetime(2026, 11, 9, 10, tzinfo=UTC)


def row(minute: int, change: float | None, hour: datetime = H10) -> dict[str, float | None]:
    return {"start": hour.timestamp() + minute * 60, "change": change}


def test_counter_changes_sum_5_minute_rows_and_clip_resets() -> None:
    rows = {
        "imp": [row(0, 0.2), row(5, 0.3), row(10, -5.0)],  # -5: counter reset, not energy
        "exp": [row(0, None)],  # known hour, unknown change
    }
    result = counter_changes(rows, ["imp", None, "exp", "pv"])
    assert list(result) == [H10]
    imp, missing, exp, pv = result[H10]
    assert imp is not None
    assert abs(imp - 0.5) < 1e-9
    assert (missing, exp, pv) == (None, None, None)


def test_import_export_skips_unknown_and_negative_changes() -> None:
    rows = {
        "imp": [row(0, 1.0), row(5, None), row(10, -3.0)],
        "exp": [row(55, 0.4), row(0, 0.6, H10.replace(hour=11))],
    }
    assert import_export(rows, "imp", "exp") == {
        H10: (1.0, 0.4),
        # No import statistics in that hour: unknown, not "nothing imported" (17.12 review).
        H10.replace(hour=11): (None, 0.6),
    }


def test_hourly_changes_keep_known_rows_only() -> None:
    assert hourly_changes([row(0, 1.5), row(0, None, H10.replace(hour=11))]) == {H10: 1.5}


def test_first_day_is_local() -> None:
    tz = ZoneInfo("Europe/Warsaw")
    late = datetime(2026, 6, 7, 23, tzinfo=UTC)  # 8.06 01:00 local
    rows = [row(0, None, datetime(2026, 6, 1, tzinfo=UTC)), row(0, 3.0, late)]
    assert first_day(rows, tz) == date(2026, 6, 8)
    assert first_day([row(0, None)], tz) is None
