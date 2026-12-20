"""When AUTO with control on sends its schedule (D-139)."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.voltems.executor.auto_send import (
    MAX_FAILURES,
    MIN_INTERVAL,
    WRITE_BUDGET,
    AutoSend,
    decide,
    differing_hours,
)
from custom_components.voltems.planner.model import DaySchedule, HourSetting, Mode

TZ = ZoneInfo("Europe/Warsaw")
NORMAL = HourSetting(
    mode=Mode.NORMAL,
    tou_soc=20,
    charge_current_a=180.0,
    discharge_current_a=180.0,
    export_limit_w=7500,
)
SENT = DaySchedule((NORMAL,) * 24)
NOW = datetime(2026, 12, 2, 10, 20, tzinfo=TZ)


def changed(*hours: int) -> DaySchedule:
    other = replace(NORMAL, tou_soc=60)
    return DaySchedule(tuple(other if h in hours else NORMAL for h in range(24)))


def run(auto: DaySchedule, **kw: object) -> AutoSend:
    args: dict[str, object] = {
        "auto": auto,
        "sent": SENT,
        "now": NOW,
        "last_send": None,
        "writes_today": 0,
        "failures": 0,
    }
    args.update(kw)
    return decide(**args)  # type: ignore[arg-type]


def test_in_sync_and_differing_hours() -> None:
    assert run(SENT) is AutoSend.IN_SYNC
    assert differing_hours(changed(3, 17), SENT) == [3, 17]
    assert differing_hours(SENT, None) == list(range(24))


@pytest.mark.parametrize(
    ("hour", "want"), [(10, "send"), (12, "send"), (13, "later"), (9, "later")]
)
def test_only_a_difference_now_or_within_the_lookahead_is_sent(hour: int, want: str) -> None:
    assert run(changed(hour)).value == want


def test_lookahead_wraps_over_midnight() -> None:
    late = datetime(2026, 12, 2, 23, 20, tzinfo=TZ)
    assert run(changed(1), now=late) is AutoSend.SEND


def test_no_send_without_a_sent_schedule_waits_for_nothing() -> None:
    assert run(SENT, sent=None) is AutoSend.SEND  # switched to AUTO before any send


@pytest.mark.parametrize("minute", [58, 59, 0, 1])
def test_not_at_the_hour_edge(minute: int) -> None:
    assert run(changed(10, 11), now=NOW.replace(minute=minute)) is AutoSend.HOUR_EDGE


def test_min_interval_budget_and_failures() -> None:
    auto = changed(10)
    recent = NOW - MIN_INTERVAL + timedelta(minutes=1)
    assert run(auto, last_send=recent) is AutoSend.TOO_SOON
    assert run(auto, last_send=NOW - MIN_INTERVAL) is AutoSend.SEND
    assert run(auto, writes_today=WRITE_BUDGET) is AutoSend.BUDGET
    assert run(auto, failures=MAX_FAILURES) is AutoSend.PAUSED
    # Nothing due: no budget or pause episode is reported either.
    assert run(changed(20), failures=MAX_FAILURES) is AutoSend.LATER


def test_interval_over_the_repeated_autumn_hour_is_real_time() -> None:
    # 17.12 review: 02:50 (UTC+2) to 02:25 (UTC+1) is 35 min, but local times of one zone
    # subtract as wall clock (-25 min): "too soon" for an hour.
    first = datetime(2026, 10, 25, 2, 50, tzinfo=TZ)
    second = datetime(2026, 10, 25, 2, 25, fold=1, tzinfo=TZ)
    assert run(changed(2), now=second, last_send=first) is AutoSend.SEND
