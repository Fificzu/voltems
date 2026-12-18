"""Checklist before switching control on (D-105): the one source of the enable conditions.

Every item is either checked by VoltEMS itself (live) or confirmed by the user for the day
(an HA backup, being at the inverter). ``ControlService.enable_blockers`` is exactly the
list of unmet items, so the panel card, the websocket command and ``switch.voltems_control``
cannot disagree. The write count of the preview is shown for information and never blocks.

Pure functions: the HA side (registry, states, store) lives in ``control.py``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
import math
from typing import Any, Final

SNAPSHOT_MAX_AGE: Final = timedelta(hours=24)


class Blocker(StrEnum):
    """Why control cannot start or a send cannot run now (i18n slugs)."""

    WRITES_LOCKED = "writes_locked"
    CONTROL_OFF = "control_off"
    OFF_GRID = "off_grid"
    GRID_UNKNOWN = "grid_unknown"
    DATA_NOT_OK = "data_not_ok"
    EXTERNAL_CHANGES = "external_changes"
    READBACK_INCOMPLETE = "readback_incomplete"
    TOU_NOT_MAPPED = "tou_not_mapped"
    SCHEDULE_INVALID = "schedule_invalid"
    NO_RECENT_SNAPSHOT = "no_recent_snapshot"
    PROXMOX_NOT_CONFIRMED = "proxmox_not_confirmed"
    PRESENCE_NOT_CONFIRMED = "presence_not_confirmed"
    PROBE_ACTIVE = "probe_active"
    # Experimental preset: a test write of every write domain is still missing (D-158).
    PRESET_NOT_VERIFIED = "preset_not_verified"


class Item(StrEnum):
    """Checklist items, in display order (i18n slugs)."""

    WRITES_UNLOCKED = "writes_unlocked"
    DATA_OK = "data_ok"
    TOU_READABLE = "tou_readable"
    QUIET = "quiet"
    RECENT_SNAPSHOT = "recent_snapshot"
    PREVIEW = "preview"  # information only
    PROXMOX_SNAPSHOT = "proxmox_snapshot"  # confirmed by the user
    PRESENT = "present"  # confirmed by the user


MANUAL_ITEMS: Final = (Item.PROXMOX_SNAPSHOT, Item.PRESENT)


@dataclass(frozen=True, slots=True)
class ChecklistInputs:
    """Everything the checklist looks at, read at one moment."""

    now: datetime
    unlocked: bool
    data_ok: bool
    tou_readable: bool
    change_in_progress: bool  # an external change episode is still open
    last_change: datetime | None  # end of the last external change episode
    quiet: timedelta
    snapshot_at: datetime | None  # newest complete copy of the inverter settings
    confirmed: frozenset[Item] = frozenset()
    preview_writes: int | None = None


@dataclass(frozen=True, slots=True)
class CheckItem:
    """One line of the checklist."""

    key: Item
    ok: bool
    manual: bool = False
    info: bool = False
    blocker: Blocker | None = None  # set when not ok
    params: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialise for the panel."""
        return {
            "key": self.key.value,
            "ok": self.ok,
            "manual": self.manual,
            "info": self.info,
            "blocker": self.blocker.value if self.blocker else None,
            "params": self.params,
        }


def quiet_remaining(inputs: ChecklistInputs) -> timedelta:
    """How long until the quiet period is over (zero = quiet now)."""
    if inputs.change_in_progress:
        return inputs.quiet
    if inputs.last_change is None:
        return timedelta(0)
    return max(timedelta(0), inputs.last_change + inputs.quiet - inputs.now)


def _check(key: Item, ok: bool, blocker: Blocker, **params: Any) -> CheckItem:
    return CheckItem(key, ok, blocker=None if ok else blocker, params=params)


def _quiet_item(inputs: ChecklistInputs) -> CheckItem:
    remaining = quiet_remaining(inputs)
    minutes = math.ceil(remaining.total_seconds() / 60)
    return _check(
        Item.QUIET,
        remaining <= timedelta(0),
        Blocker.EXTERNAL_CHANGES,
        remaining_min=minutes,
        in_progress=inputs.change_in_progress,
        quiet_min=int(inputs.quiet.total_seconds() // 60),
    )


def _snapshot_item(inputs: ChecklistInputs) -> CheckItem:
    at = inputs.snapshot_at
    ok = at is not None and timedelta(0) <= inputs.now - at <= SNAPSHOT_MAX_AGE
    return _check(
        Item.RECENT_SNAPSHOT,
        ok,
        Blocker.NO_RECENT_SNAPSHOT,
        created=at.isoformat() if at is not None else None,
        max_age_h=int(SNAPSHOT_MAX_AGE.total_seconds() // 3600),
    )


def _manual_item(key: Item, inputs: ChecklistInputs, blocker: Blocker) -> CheckItem:
    ok = key in inputs.confirmed
    return CheckItem(key, ok, manual=True, blocker=None if ok else blocker)


def build_checklist(inputs: ChecklistInputs) -> list[CheckItem]:
    """All items in display order."""
    items = [
        _check(Item.WRITES_UNLOCKED, inputs.unlocked, Blocker.WRITES_LOCKED),
        _check(Item.DATA_OK, inputs.data_ok, Blocker.DATA_NOT_OK),
        _check(Item.TOU_READABLE, inputs.tou_readable, Blocker.READBACK_INCOMPLETE),
        _quiet_item(inputs),
        _snapshot_item(inputs),
    ]
    if inputs.preview_writes is not None:
        items.append(
            CheckItem(Item.PREVIEW, True, info=True, params={"writes": inputs.preview_writes})
        )
    items.append(_manual_item(Item.PROXMOX_SNAPSHOT, inputs, Blocker.PROXMOX_NOT_CONFIRMED))
    items.append(_manual_item(Item.PRESENT, inputs, Blocker.PRESENCE_NOT_CONFIRMED))
    return items


def blockers_of(items: Sequence[CheckItem]) -> list[Blocker]:
    """Return the unmet items as blockers, in display order (empty = control may start)."""
    return [item.blocker for item in items if item.blocker is not None]
