"""Order of ToU start-time writes on inverters with constrained time windows (D-062).

The Sunsynk add-on only accepts a start time between the neighbouring slots' current starts,
inclusive, cyclically over midnight (D-059). Writing the six targets in the wrong order gets
writes rejected. This module plans a sequence of single-slot writes in which every write is
inside its window at the moment it is made.

Pure functions; times are minutes from midnight.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from ..planner.model import MINUTES_PER_DAY

DEFAULT_LIMIT: Final = 18


class WriteOrderError(Exception):
    """No valid sequence within the write limit (never guess: the caller aborts)."""


@dataclass(frozen=True, slots=True)
class TimeWrite:
    """Write ``minute`` to the start time of slot ``slot`` (0-based)."""

    slot: int
    minute: int


def in_window(value: int, prev: int, nxt: int, period: int = MINUTES_PER_DAY) -> bool:
    """Whether ``value`` lies on the cyclic arc from ``prev`` forward to ``nxt``, inclusive.

    Equal neighbours leave a single allowed value (conservative: the add-on's behaviour
    for that case is unverified).
    """
    return (value - prev) % period <= (nxt - prev) % period


def window(times: Sequence[int], slot: int) -> tuple[int, int]:
    """Neighbour starts bounding ``slot``'s start time."""
    count = len(times)
    return times[(slot - 1) % count], times[(slot + 1) % count]


def window_options(
    times: Sequence[int], slot: int, step: int, period: int = MINUTES_PER_DAY
) -> list[int]:
    """All values the add-on offers for ``slot`` (its ``options`` attribute)."""
    prev, nxt = window(times, slot)
    span = (nxt - prev) % period
    return [(prev + offset) % period for offset in range(0, span + 1, step)]


def is_cyclic_order(times: Sequence[int], period: int = MINUTES_PER_DAY) -> bool:
    """Whether the starts go once around the clock in slot order (equal starts allowed)."""
    gaps = sum((times[(i + 1) % len(times)] - times[i]) % period for i in range(len(times)))
    return gaps in (0, period)


def is_valid_sequence(
    current: Sequence[int],
    target: Sequence[int],
    writes: Sequence[TimeWrite],
    period: int = MINUTES_PER_DAY,
) -> bool:
    """Replay ``writes``: each inside its window, ending exactly at ``target``."""
    times = list(current)
    for write in writes:
        prev, nxt = window(times, write.slot)
        if not in_window(write.minute, prev, nxt, period):
            return False
        times[write.slot] = write.minute
    return times == list(target)


def _unroll(times: Sequence[int], first: int, period: int) -> list[int]:
    positions = [first]
    for i in range(1, len(times)):
        positions.append(positions[-1] + (times[i] - times[i - 1]) % period)
    return positions


def _plan_on_line(
    pos: list[int], tgt: Sequence[int], step: int, period: int, limit: int
) -> list[TimeWrite] | None:
    """Greedy on the unrolled (periodic) line, where the order of slots never changes."""
    count = len(pos)

    def bounds(i: int) -> tuple[int, int]:
        left = pos[i - 1] if i > 0 else pos[-1] - period
        right = pos[i + 1] if i < count - 1 else pos[0] + period
        return left, right

    writes: list[TimeWrite] = []

    def move(i: int, value: int) -> None:
        pos[i] = value
        writes.append(TimeWrite(i, value % period))

    while pos != list(tgt):
        progress = False
        # Left movers resolve in ascending order, right movers in descending order.
        for i in [*range(count), *reversed(range(count))]:
            left, right = bounds(i)
            if pos[i] != tgt[i] and left <= tgt[i] <= right:
                move(i, tgt[i])
                progress = True
        if not progress:
            # Every unfinished slot is blocked by a neighbour moving the same way (a
            # rotation). Advance the slot with the most room, stopping one step short of the
            # neighbour when possible so no slot collapses to zero length.
            best: tuple[int, int, int] | None = None
            for i in range(count):
                if pos[i] == tgt[i]:
                    continue
                left, right = bounds(i)
                edge = right if tgt[i] > pos[i] else left
                towards = 1 if edge > pos[i] else -1
                value = edge - towards * step
                if (value - pos[i]) * towards <= 0:
                    value = edge
                room = abs(value - pos[i])
                if room and (best is None or room > best[0]):
                    best = (room, i, value)
            if best is None:
                return None
            move(best[1], best[2])
        if len(writes) > limit:
            return None
    return writes


def plan_time_writes(
    current: Sequence[int],
    target: Sequence[int],
    *,
    step: int = 15,
    limit: int = DEFAULT_LIMIT,
    period: int = MINUTES_PER_DAY,
) -> list[TimeWrite]:
    """Plan writes taking ``current`` start times to ``target``; empty when equal.

    Raises ``WriteOrderError`` when the inputs are not in cyclic order or no valid sequence
    fits in ``limit`` writes. Both strictly increasing programs (what the compiler produces,
    D-061) always succeed with at most one write per slot.
    """
    if len(current) != len(target) or not current:
        msg = "current and target must have the same, non-zero length"
        raise WriteOrderError(msg)
    if not (is_cyclic_order(current, period) and is_cyclic_order(target, period)):
        msg = "start times are not in cyclic slot order"
        raise WriteOrderError(msg)
    if list(current) == list(target):
        return []
    lifted = _unroll(current, current[0], period)
    offset = (target[0] - current[0]) % period
    candidates: list[list[TimeWrite]] = []
    for first in (current[0] + offset, current[0] + offset - period):
        planned = _plan_on_line(list(lifted), _unroll(target, first, period), step, period, limit)
        if planned is not None and is_valid_sequence(current, target, planned, period):
            candidates.append(planned)
    if not candidates:
        msg = f"no write sequence within {limit} writes"
        raise WriteOrderError(msg)
    return min(candidates, key=len)
