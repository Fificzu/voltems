"""Event log kept for 30 days in a Store (07). Minimal E4a version (D-058); E5 extends it.

Events are language-neutral: ``key`` is an i18n slug and ``params`` its parameters; the panel
translates. ``details`` hold machine-readable data (diffs, values).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
import logging
from typing import Any, Final

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .model import AuditEvent, EventType, prune

_LOGGER = logging.getLogger(__name__)

STORAGE_KEY: Final = "voltems.audit"
STORAGE_VERSION: Final = 1
SAVE_DELAY: Final = 10.0  # seconds; bursts are written once


class AuditLog:
    """Persistent, append-only log; listeners are told about every new event."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self._events: list[AuditEvent] = []
        self._listeners: list[Callable[[AuditEvent], None]] = []

    async def async_load(self) -> None:
        """Restore stored events; malformed entries are dropped one by one."""
        raw = await self._store.async_load()
        events: list[AuditEvent] = []
        for item in (raw or {}).get("events", []):
            try:
                events.append(AuditEvent.from_dict(item))
            except KeyError, TypeError, ValueError:
                _LOGGER.debug("Dropping malformed audit event")
        self._events = prune(events, dt_util.utcnow())

    @callback
    def async_add(self, event: AuditEvent) -> None:
        """Append an event and schedule a save."""
        self._events = prune([*self._events, event], dt_util.utcnow())
        self._store.async_delay_save(self._as_dict, SAVE_DELAY)
        for listener in list(self._listeners):
            listener(event)

    @callback
    def async_add_listener(self, listener: Callable[[AuditEvent], None]) -> Callable[[], None]:
        """Call ``listener`` for every new event."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    async def async_flush(self) -> None:
        """Write pending events now (before an entry reload or unload)."""
        await self._store.async_save(self._as_dict())

    def events(
        self, types: Iterable[EventType] | None = None, limit: int = 100
    ) -> list[AuditEvent]:
        """Newest first, optionally filtered by type."""
        wanted = set(types) if types is not None else None
        selected = [e for e in reversed(self._events) if wanted is None or e.type in wanted]
        return selected[:limit]

    def _as_dict(self) -> dict[str, Any]:
        return {"events": [e.to_dict() for e in self._events]}
