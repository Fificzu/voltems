"""When AUTO with control on sends its schedule to the inverter (D-139).

AUTO replans every 15 minutes and adopts a new plan when it gains more than the hysteresis or
the SOC drifts. In the shadow week (6-15.11) that was 6-40 adoptions a day, so sending each one
would break the daily write limit. A send therefore waits until the difference matters: the
adopted schedule differs from the sent one in the current hour or the next ``LOOKAHEAD_HOURS``
(later changes may still change again). Further:

- not in the last and the first ``HOUR_EDGE_MIN`` minutes of an hour (the hourly globals at
  XX:00:01 and the inverter's slot boundaries run then);
- at least ``MIN_INTERVAL`` between two AUTO sends;
- not when the day's writes reached ``WRITE_BUDGET`` (the guard's own limit is higher, so
  repairs and hourly globals keep room);
- not after ``MAX_FAILURES`` failed sends in a row (until AUTO is switched off and on again or
  a send succeeds).

Pure, no HA imports.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Final

from ..planner.model import HOURS_PER_DAY, DaySchedule

LOOKAHEAD_HOURS: Final = 2
HOUR_EDGE_MIN: Final = 2
MIN_INTERVAL: Final = timedelta(minutes=30)
WRITE_BUDGET: Final = 150
MAX_FAILURES: Final = 3


class AutoSend(StrEnum):
    """Outcome of the check."""

    SEND = "send"
    IN_SYNC = "in_sync"  # the sent schedule is AUTO's
    LATER = "later"  # differs only in hours further than the lookahead
    HOUR_EDGE = "hour_edge"
    TOO_SOON = "too_soon"
    BUDGET = "budget"
    PAUSED = "paused"


def differing_hours(auto: DaySchedule, sent: DaySchedule | None) -> list[int]:
    """Local hours whose settings differ (all of them without a sent schedule)."""
    if sent is None:
        return list(range(HOURS_PER_DAY))
    return [h for h in range(HOURS_PER_DAY) if auto.hours[h] != sent.hours[h]]


def decide(  # noqa: PLR0913 - every input of the decision explicit
    *,
    auto: DaySchedule,
    sent: DaySchedule | None,
    now: datetime,
    last_send: datetime | None,
    writes_today: int,
    failures: int,
) -> AutoSend:
    """Whether to send AUTO's schedule now; ``now`` is local time."""
    differing = set(differing_hours(auto, sent))
    if not differing:
        return AutoSend.IN_SYNC
    soon = {(now.hour + k) % HOURS_PER_DAY for k in range(LOOKAHEAD_HOURS + 1)}
    if not differing & soon:
        return AutoSend.LATER
    if failures >= MAX_FAILURES:
        return AutoSend.PAUSED
    if now.minute < HOUR_EDGE_MIN or now.minute >= 60 - HOUR_EDGE_MIN:
        return AutoSend.HOUR_EDGE
    if writes_today >= WRITE_BUDGET:
        return AutoSend.BUDGET
    # In UTC: two local times of one zone subtract as wall clock, and the repeated hour of the
    # autumn change made 35 minutes look like -25 (17.12 review).
    if last_send is not None and now.astimezone(UTC) - last_send.astimezone(UTC) < MIN_INTERVAL:
        return AutoSend.TOO_SOON
    return AutoSend.SEND
