"""Physical ToU vs expected, and detection of external changes (03, D-058, D-059).

E4a: report only. With control on (E4b) the same report drives a diff-only repair, at most
once per 5 minutes, then escalation (``RepairPolicy``, D-097).

External changes (e.g. another controller's writes) are grouped into *episodes*: changes less than
``EPISODE_GAP`` apart belong together, so a burst of writes (or two controllers fighting over
one switch, D-059) is one log entry with transition counts, not hundreds.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Final

from ..planner.model import ToUProgram

Value = str | float | bool
EPISODE_GAP: Final = timedelta(seconds=120)
_SLOT_FIELDS: Final = (("time", "start_min"), ("capacity", "soc"), ("power", "power_w"))


@dataclass(slots=True)
class FieldDelta:
    """How one field moved during an episode."""

    before: Value
    after: Value
    transitions: int = 1

    def to_dict(self) -> dict[str, Any]:
        """Serialise for the audit log."""
        return {"before": self.before, "after": self.after, "transitions": self.transitions}


@dataclass(slots=True)
class Episode:
    """Changes close together in time."""

    start: datetime
    end: datetime
    changes: dict[str, FieldDelta] = field(default_factory=dict)

    @property
    def net_changes(self) -> dict[str, FieldDelta]:
        """Fields whose value differs at the end (a flap back and forth is not net)."""
        return {name: d for name, d in self.changes.items() if d.before != d.after}

    @property
    def transitions(self) -> int:
        """Number of observed value changes in the episode."""
        return sum(d.transitions for d in self.changes.values())


class ChangeTracker:
    """Turns a stream of field values into episodes of changes.

    The first known value of a field is the baseline. ``None`` (unknown/unavailable, e.g. during
    an HA restart) is not a change: the next known value is compared with the last known one.
    """

    def __init__(self, gap: timedelta = EPISODE_GAP) -> None:
        self._gap = gap
        self._known: dict[str, Value] = {}
        self._open: Episode | None = None

    @property
    def open_episode(self) -> Episode | None:
        """The episode still collecting changes."""
        return self._open

    def observe(self, ts: datetime, name: str, value: Value | None) -> Episode | None:
        """Record a value; returns an episode closed by this change, if any."""
        if value is None:
            return None
        previous = self._known.get(name)
        self._known[name] = value
        if previous is None or previous == value:
            return None
        closed = self.flush(ts)
        if self._open is None:
            self._open = Episode(ts, ts)
        episode = self._open
        episode.end = ts
        delta = episode.changes.get(name)
        if delta is None:
            episode.changes[name] = FieldDelta(previous, value)
        else:
            delta.after = value
            delta.transitions += 1
        return closed

    def accept(self, name: str, value: Value | None) -> None:
        """Take a value as the new baseline without an episode (VoltEMS's own write, D-098)."""
        if value is not None:
            self._known[name] = value

    def flush(self, now: datetime) -> Episode | None:
        """Close and return the open episode when nothing changed for ``gap``."""
        if self._open is not None and now - self._open.end >= self._gap:
            closed, self._open = self._open, None
            return closed
        return None


class SyncStatus(StrEnum):
    """Physical program vs the expected one."""

    IN_SYNC = "in_sync"
    OUT_OF_SYNC = "out_of_sync"
    NO_EXPECTED = "no_expected"  # nothing to compare with (no schedule marked as applied)
    UNREADABLE = "unreadable"  # partial readback: never counts as in sync


@dataclass(frozen=True, slots=True)
class SyncReport:
    """Result of comparing; ``differences`` are (1-based slot, part) pairs."""

    status: SyncStatus
    differences: tuple[tuple[int, str], ...] = ()

    @property
    def in_sync(self) -> bool | None:
        """``True``/``False`` when comparable, ``None`` when unknown."""
        if self.status is SyncStatus.IN_SYNC:
            return True
        if self.status is SyncStatus.OUT_OF_SYNC:
            return False
        return None


def compare(expected: ToUProgram | None, actual: ToUProgram | None) -> SyncReport:
    """Compare slot by slot (exact: an equivalent but different split is out of sync)."""
    if actual is None:
        return SyncReport(SyncStatus.UNREADABLE)
    if expected is None:
        return SyncReport(SyncStatus.NO_EXPECTED)
    if len(expected.slots) != len(actual.slots):
        return SyncReport(SyncStatus.OUT_OF_SYNC, ((0, "slots"),))
    differences: list[tuple[int, str]] = []
    for index, (want, got) in enumerate(zip(expected.slots, actual.slots, strict=True), start=1):
        for part, attr in _SLOT_FIELDS:
            if getattr(want, attr) != getattr(got, attr):
                differences.append((index, part))
        if want.charge != got.charge:
            differences.append((index, "charge"))
    status = SyncStatus.OUT_OF_SYNC if differences else SyncStatus.IN_SYNC
    return SyncReport(status, tuple(differences))


def episode_summary(episode: Episode) -> dict[str, Any]:
    """Audit-log details of an episode."""
    return {
        "start": episode.start.isoformat(),
        "end": episode.end.isoformat(),
        "transitions": episode.transitions,
        "changes": {name: d.to_dict() for name, d in sorted(episode.changes.items())},
    }


# ── repair with control on (E4b, D-097) ────────────────────────────────

REPAIR_INTERVAL: Final = timedelta(minutes=5)
REPAIR_WINDOW: Final = timedelta(hours=1)
REPAIR_MAX_ATTEMPTS: Final = 3


class RepairDecision(StrEnum):
    """What the 60 s check should do about the physical state."""

    NONE = "none"  # in sync, nothing to compare, control off or unreadable
    REPAIR = "repair"  # write the difference now (diff-only, through the guard)
    WAIT = "wait"  # out of sync, but the last attempt is too recent
    PAUSED = "paused"  # escalated: no more repairs until resumed


class RepairOutcome(StrEnum):
    """How a repair attempt ended (from the ToU or runtime transaction)."""

    DONE = "done"  # committed or nothing to do
    REFUSED = "refused"  # rejected or rolled back: state unchanged
    MIXED = "mixed"  # rollback incomplete: escalate at once


@dataclass(slots=True)
class RepairPolicy:
    """Repair pacing: one attempt per ``REPAIR_INTERVAL``, then escalation.

    ``REPAIR_MAX_ATTEMPTS`` within an hour (another controller pulling the other way, D-059)
    or a mixed state pause the repair. Only ``resume`` lifts the pause (the user, or turning
    control off and on).
    """

    attempts: list[datetime] = field(default_factory=list)
    paused: bool = False

    def decide(self, now: datetime, status: SyncStatus, control_on: bool) -> RepairDecision:
        """Decide for this check; never repairs what cannot be read (fail-closed)."""
        self.attempts = [t for t in self.attempts if now - t < REPAIR_WINDOW]
        if not control_on or status is not SyncStatus.OUT_OF_SYNC:
            return RepairDecision.NONE
        if self.paused:
            return RepairDecision.PAUSED
        if self.attempts and now - self.attempts[-1] < REPAIR_INTERVAL:
            return RepairDecision.WAIT
        return RepairDecision.REPAIR

    def record(self, now: datetime, outcome: RepairOutcome) -> bool:
        """Remember an attempt; True when this one escalates (pause + notification)."""
        self.attempts.append(now)
        if outcome is RepairOutcome.MIXED or len(self.attempts) >= REPAIR_MAX_ATTEMPTS:
            escalated = not self.paused
            self.paused = True
            return escalated
        return False

    def pause(self) -> None:
        """Stop repairs at once (a failed test write left the inverter unsure, D-106)."""
        self.paused = True

    def resume(self) -> None:
        """Allow repairs again (user action or control switched off and on)."""
        self.paused = False
        self.attempts.clear()

    def to_dict(self) -> dict[str, Any]:
        """Serialise: a reload (every saved setting) must not lift a pause (20.12 review)."""
        return {"paused": self.paused, "attempts": [t.isoformat() for t in self.attempts]}

    @classmethod
    def from_dict(cls, raw: object) -> RepairPolicy:
        """Deserialise; unreadable attempts are dropped."""
        if not isinstance(raw, dict):
            return cls()
        attempts: list[datetime] = []
        for value in raw.get("attempts") or []:
            try:
                attempts.append(datetime.fromisoformat(str(value)))
            except ValueError:
                continue
        return cls(attempts=attempts, paused=bool(raw.get("paused", False)))
