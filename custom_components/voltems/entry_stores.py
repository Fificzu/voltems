"""Stores that belong to one config entry: the control state and what is known of its battery."""

from __future__ import annotations

from typing import Any, Final

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .auto_service import STORAGE_KEY as PLAN_KEY
from .executor.control import STORAGE_KEY as CONTROL_KEY
from .executor.snapshot import STORAGE_KEY as SNAPSHOTS_KEY
from .full_charge_service import STORAGE_KEY as FULL_CHARGE_KEY
from .plan_history import STORAGE_KEY as PLAN_HISTORY_KEY
from .planner.schedule_store import STORAGE_KEY as SCHEDULE_KEY

ENTRY_STORES: Final = (
    CONTROL_KEY,
    SCHEDULE_KEY,
    PLAN_KEY,
    PLAN_HISTORY_KEY,
    SNAPSHOTS_KEY,
    FULL_CHARGE_KEY,
)


async def async_remove_entry_stores(hass: HomeAssistant) -> None:
    """Remove them, so a new entry starts with control off and nothing sent or expected.

    Called when the entry is removed (D-160) and before the wizard creates one (D-170). History
    (log, statistics, settings backups, learned consumption) stays for the new entry.
    """
    for key in ENTRY_STORES:
        await Store[dict[str, Any]](hass, 1, key).async_remove()
