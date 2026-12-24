"""Periodic full charge for cell balancing (pure, D-168).

LFP cells balance, and the BMS calibrates its SOC, only near 100 %. The user asks for a full
battery at least every ``days`` days, held for ``hours``. This module remembers when the battery
was full (``Run``), tells when the next full charge is due and lists the windows AUTO may hold it
in. The planner (``auto.make_plan``) prices each window; nothing here knows prices.

"Full" is ``FULL_SOC``: a battery resting at 100 % without any charging reads 99 % after an hour
or two (150 days of the reference installation), and it still counts.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

HOUR: Final = timedelta(hours=1)
FULL_SOC: Final = 99.0
# A hole in the readings this short does not end a run: an HA restart, a reload.
MAX_GAP: Final = timedelta(minutes=30)
# Shorter runs can never count (the setting starts at 1 h) and are not worth keeping.
MIN_RUN: Final = timedelta(minutes=30)
KEEP: Final = timedelta(days=100)  # longer than the longest interval (MAX_DAYS)
DEFAULT_DAYS: Final = 10
DEFAULT_HOURS: Final = 3
MAX_DAYS: Final = 90
MAX_HOURS: Final = 12
# Price of finishing an hour after the deadline. A day late costs 6 PLN, so an overdue charge
# takes the next cheap night instead of waiting for a slightly cheaper one; the 10 h from noon
# to that night cost 2.50 PLN, less than buying a large charge at the peak price.
LATE_PLN_H: Final = 0.25
# Windows past the deadline are only looked for this far ahead.
LATE_SEARCH: Final = timedelta(hours=24)
# Windows this close to the cheapest (PLN) count as equal and the earliest wins: the real battery
# fills slower near 100 % than in the model, so the spare hours belong after the hold.
NEAR_TIE_PLN: Final = 0.10
_EPS_H: Final = 1e-6


# ── history: when was the battery full ─────────────────────────────────


@dataclass(frozen=True, slots=True)
class Run:
    """An unbroken time at FULL_SOC or above (UTC)."""

    start: datetime
    end: datetime

    @property
    def hours(self) -> float:
        """Length in hours."""
        return (self.end - self.start) / HOUR


def merge(runs: Iterable[Run]) -> tuple[Run, ...]:
    """Join overlapping or touching runs, oldest first (live readings and statistics overlap)."""
    merged: list[Run] = []
    for run in sorted(runs, key=lambda r: (r.start, r.end)):
        if merged and run.start <= merged[-1].end:
            last = merged[-1]
            merged[-1] = Run(last.start, max(last.end, run.end))
        else:
            merged.append(run)
    return tuple(merged)


def runs_from_rows(rows: Iterable[Mapping[str, Any]]) -> tuple[Run, ...]:
    """Find the runs in recorder statistics of the SOC: adjacent rows whose minimum was full."""
    full = (
        Run(
            datetime.fromtimestamp(float(row["start"]), UTC),
            datetime.fromtimestamp(float(row["end"]), UTC),
        )
        for row in rows
        if row.get("min") is not None and float(row["min"]) >= FULL_SOC
    )
    return merge(full)


@dataclass(frozen=True, slots=True)
class History:
    """Full-battery runs, the newest possibly still going on."""

    runs: tuple[Run, ...] = ()
    running: bool = False  # the newest run goes on while the readings stay full

    def current(self, now: datetime) -> Run | None:
        """Return the run going on at ``now``; None when not full or not read for too long."""
        if not self.running or not self.runs or now - self.runs[-1].end > MAX_GAP:
            return None
        return self.runs[-1]

    def observe(self, soc: float | None, now: datetime) -> History:
        """Take one SOC reading; an unknown SOC changes nothing (MAX_GAP decides)."""
        if soc is None:
            return self
        current = self.current(now)
        if soc < FULL_SOC:
            return History(self._closed(now), running=False) if self.running else self
        if current is not None:
            return History((*self.runs[:-1], Run(current.start, max(current.end, now))), True)
        return History((*self._closed(now), Run(now, now)), running=True)

    def _closed(self, now: datetime) -> tuple[Run, ...]:
        """Finished runs worth keeping."""
        return tuple(r for r in self.runs if r.end - r.start >= MIN_RUN and now - r.end <= KEEP)

    def with_past(self, past: Iterable[Run]) -> History:
        """Add runs found in the statistics."""
        merged = merge((*self.runs, *past))
        # The newest run is still the live one only if nothing later came from the statistics.
        live = self.running and bool(self.runs) and merged[-1].end == self.runs[-1].end
        return History(merged, live)

    def last_full(self, hours: float) -> datetime | None:
        """End of the newest run of at least ``hours``; None when there is none."""
        return next((r.end for r in reversed(self.runs) if r.hours >= hours - _EPS_H), None)

    def to_dict(self) -> dict[str, Any]:
        """Serialise for the Store."""
        return {
            "runs": [[r.start.isoformat(), r.end.isoformat()] for r in self.runs],
            "running": self.running,
        }

    @classmethod
    def from_dict(cls, raw: object) -> History:
        """Parse stored data; invalid runs are dropped, never raise."""
        if not isinstance(raw, Mapping):
            return cls()
        stored = raw.get("runs")
        runs: list[Run] = []
        for item in stored if isinstance(stored, list) else []:
            try:
                start, end = (datetime.fromisoformat(str(part)) for part in item)
                if start.tzinfo is not None and end.tzinfo is not None and start <= end:
                    runs.append(Run(start, end))
            except TypeError, ValueError:
                continue
        return cls(merge(runs), bool(runs) and raw.get("running") is True)


# ── demand: is a full charge due ───────────────────────────────────────


@dataclass(frozen=True, slots=True)
class Status:
    """Where the periodic full charge stands."""

    last_full: datetime | None  # end of the last full charge that counted; None = unknown
    due: datetime  # the next one should be finished by then
    progress_h: float  # hours the battery has been full now (0 = not full)


def status(history: History, days: int, hours: int, now: datetime) -> Status:
    """Return the deadline and progress; without any known full charge it is due now."""
    last = history.last_full(hours)
    current = history.current(now)
    return Status(
        last_full=last,
        due=last + timedelta(days=days) if last is not None else now,
        progress_h=current.hours if current is not None else 0.0,
    )


@dataclass(frozen=True, slots=True)
class FullDemand:
    """A full charge AUTO has to fit into its plan."""

    due: datetime
    hours: float
    progress_h: float = 0.0
    # Start of the window the adopted plan holds: kept unless another is better by ``stick_pln``,
    # so equal nights do not swap places at every replan.
    keep: datetime | None = None
    stick_pln: float = 0.0


def demand(state: Status, hours: int, keep: datetime | None = None) -> FullDemand | None:
    """Return the full charge to plan; None while the battery is full for long enough already."""
    if state.progress_h >= hours - _EPS_H:
        return None
    return FullDemand(due=state.due, hours=hours, progress_h=state.progress_h, keep=keep)


# ── windows: where the plan may hold it ────────────────────────────────


@dataclass(frozen=True, slots=True)
class FullWindow:
    """Plan hours ``first``..``end`` (exclusive) that hold the battery full."""

    first: int
    end: int

    def holds(self, t: int) -> bool:
        """Tell whether hour ``t`` starts and ends full."""
        return self.first <= t < self.end

    def needs(self, t: int) -> bool:
        """Tell whether hour ``t`` must end full: the held hours and the one filling up."""
        return self.first - 1 <= t < self.end


def windows(
    starts: Sequence[datetime], fractions: Sequence[float], want: FullDemand, *, full_now: bool
) -> list[FullWindow]:
    """List the windows of the horizon that hold the battery full for long enough.

    A window from the running hour needs a full battery now and counts the time it has been
    full; any later one starts over. ``fractions``: the share of each hour still ahead.
    """
    if not starts:
        return []
    found: list[FullWindow] = []
    latest = max(want.due, starts[0] + LATE_SEARCH)
    for first in range(0 if full_now else 1, len(starts)):
        needed = want.hours - (want.progress_h if first == 0 else 0.0)
        end = first
        while end < len(starts) and needed > _EPS_H:
            needed -= fractions[end]
            end += 1
        if needed > _EPS_H or (found and starts[end - 1] + HOUR > latest):
            break
        found.append(FullWindow(first, end))
    return found


def late_cost(window: FullWindow, starts: Sequence[datetime], want: FullDemand) -> float:
    """PLN for finishing after the deadline."""
    late = (starts[window.end - 1] + HOUR - want.due) / HOUR
    return LATE_PLN_H * max(0.0, late)


def _ranked[T](
    items: Sequence[T], score: Callable[[T], float], first: Callable[[T], int]
) -> list[T]:
    """Best first; items within NEAR_TIE_PLN of the best lead, in the order of their start."""
    tie = min(score(i) for i in items) + NEAR_TIE_PLN
    near = sorted((i for i in items if score(i) <= tie), key=first)
    return [*near, *sorted((i for i in items if score(i) > tie), key=score)]


def pick[T](
    scored: Sequence[tuple[FullWindow, float, T]],
    starts: Sequence[datetime],
    want: FullDemand,
) -> tuple[FullWindow, float, T]:
    """Pick the cheapest window, the earliest of near-equal ones.

    The window held or planned already stays unless that one is better by ``stick_pln``.
    """
    best = _ranked(scored, lambda s: s[1], lambda s: s[0].first)[0]
    kept = next((s for s in scored if is_kept(s[0], starts, want)), None)
    return kept if kept is not None and kept[1] <= best[1] + want.stick_pln else best


def is_kept(window: FullWindow, starts: Sequence[datetime], want: FullDemand) -> bool:
    """Tell whether ``window`` goes on with the hold under way or the adopted plan's window."""
    if window.first == 0 and want.progress_h > 0:
        return True
    return want.keep is not None and starts[window.first] == want.keep


def shortlist(
    found: Sequence[FullWindow],
    score: Callable[[FullWindow], float],
    starts: Sequence[datetime],
    want: FullDemand,
    limit: int,
) -> list[FullWindow]:
    """Keep the ``limit`` best windows by a cheap ``score``, plus the one to stick to."""
    if len(found) <= limit:
        return list(found)
    scores = {w: score(w) for w in found}
    ranked = _ranked(found, scores.__getitem__, lambda w: w.first)
    kept = [w for w in ranked[limit:] if is_kept(w, starts, want)]
    return [*ranked[:limit], *kept]
