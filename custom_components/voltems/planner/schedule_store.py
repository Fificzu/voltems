"""Store of the Manual schedule: the working draft and the schedule marked as applied (E4a).

In E4a "applied" means the user set the instruction on the inverter by hand ("Ustawiłem
ręcznie"); its program becomes the expected one for the sync check.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
import logging
from typing import Any, Final

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store

from .model import (
    DaySchedule,
    ToUProgram,
    program_from_list,
    program_to_list,
    schedule_from_list,
    schedule_to_list,
)

_LOGGER = logging.getLogger(__name__)

STORAGE_KEY: Final = "voltems.schedule"
STORAGE_VERSION: Final = 1
DRAFT_SAVE_DELAY: Final = 2.0
SOURCES: Final = frozenset({"auto", "manual"})


@dataclass(frozen=True, slots=True)
class AppliedSchedule:
    """A schedule the user confirmed as set on the inverter."""

    hours: DaySchedule
    program: ToUProgram
    at: datetime
    # Who made it: "auto" or "manual" (D-155). Stored, not derived from equality with AUTO's
    # newest plan: while that plan waits for its send, the sent AUTO schedule is still AUTO's.
    source: str = "manual"

    def to_dict(self) -> dict[str, Any]:
        """Serialise."""
        return {
            "hours": schedule_to_list(self.hours),
            "program": program_to_list(self.program),
            "at": self.at.isoformat(),
            "source": self.source,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AppliedSchedule:
        """Deserialise; raises on malformed data (no source: stored before D-155, Manual)."""
        source = str(data.get("source", "manual"))
        if source not in SOURCES:
            msg = f"unknown source {source}"
            raise ValueError(msg)
        return cls(
            schedule_from_list(data["hours"]),
            program_from_list(data["program"]),
            datetime.fromisoformat(str(data["at"])),
            source,
        )


class ScheduleStore:
    """Persistent draft + applied schedule."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self.draft: DaySchedule | None = None
        self.applied: AppliedSchedule | None = None
        self._listeners: list[Callable[[], None]] = []

    async def async_load(self) -> None:
        """Restore; a malformed part is dropped (never half-trusted)."""
        raw = await self._store.async_load() or {}
        try:
            draft = raw.get("draft")
            self.draft = schedule_from_list(draft) if draft is not None else None
        except KeyError, TypeError, ValueError:
            _LOGGER.warning("Stored schedule draft is invalid; starting a new one")
            self.draft = None
        try:
            applied = raw.get("applied")
            self.applied = AppliedSchedule.from_dict(applied) if applied is not None else None
        except KeyError, TypeError, ValueError:
            _LOGGER.warning("Stored applied schedule is invalid; nothing is expected now")
            self.applied = None

    @property
    def expected_program(self) -> ToUProgram | None:
        """Program the inverter should have (None = nothing confirmed yet)."""
        return self.applied.program if self.applied is not None else None

    @callback
    def async_set_draft(self, draft: DaySchedule) -> None:
        """Replace the draft (saved shortly after; edits come in bursts)."""
        self.draft = draft
        self._store.async_delay_save(self._as_dict, DRAFT_SAVE_DELAY)

    async def async_set_applied(self, applied: AppliedSchedule) -> None:
        """Remember what was set on the inverter; saved at once."""
        self.applied = applied
        await self._store.async_save(self._as_dict())
        for listener in list(self._listeners):
            listener()

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Call ``listener`` when the applied schedule changes."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    async def async_flush(self) -> None:
        """Write a pending draft now (before an entry reload or unload)."""
        await self._store.async_save(self._as_dict())

    def as_dict(self) -> dict[str, Any]:
        """Serialise the draft and the applied schedule (backups, export)."""
        return self._as_dict()

    async def async_restore(self, raw: dict[str, Any] | None) -> None:
        """Replace the draft from a backup or import (validated here); keep what was sent.

        The applied schedule is the inverter's state, not configuration: restored from an old
        backup or another installation, the 60 s check took the inverter for out of sync and
        "repaired" it to that program, without a send or a preview (20.12 review).
        """
        draft = (raw or {}).get("draft")
        self.draft = schedule_from_list(draft) if draft is not None else None
        await self._store.async_save(self._as_dict())
        for listener in list(self._listeners):
            listener()

    def _as_dict(self) -> dict[str, Any]:
        return {
            "draft": schedule_to_list(self.draft) if self.draft is not None else None,
            "applied": self.applied.to_dict() if self.applied is not None else None,
        }
