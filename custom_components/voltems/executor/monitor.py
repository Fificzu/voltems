"""Read-only watch of the physical ToU program and control settings (E4a, D-058).

Keeps the current program, compares it with the expected one, and logs external changes (e.g.
another controller's writes) as episodes in the audit log. Never writes anything.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
import logging
from typing import Final

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.util import dt as dt_util

from ..adapter.fields import catalog
from ..adapter.mapping import InverterMapping
from ..adapter.tou import (
    ToUEntities,
    Value,
    canonical_value,
    observe,
    observed_entities,
    read_program,
)
from ..audit.log import AuditLog
from ..audit.model import AuditEvent, EventType, Severity
from ..const import SIGNAL_UPDATE
from ..ha_adapter import snapshot_of, state_lookup
from ..planner.model import ToUProgram
from .reconcile import ChangeTracker, Episode, SyncReport, compare, episode_summary

_LOGGER = logging.getLogger(__name__)

TICK: Final = timedelta(seconds=30)
OWN_WRITE_WINDOW: Final = timedelta(minutes=2)
EXTERNAL_CHANGE_KEY: Final = "tou_change_external"


def episode_event(episode: Episode) -> AuditEvent:
    """Audit event describing an external change episode."""
    net = episode.net_changes
    return AuditEvent(
        ts=episode.end,
        type=EventType.TOU_CHANGE,
        severity=Severity.INFO,
        key=EXTERNAL_CHANGE_KEY,
        params={"fields": len(net), "transitions": episode.transitions},
        details=episode_summary(episode),
    )


class ToUMonitor:
    """Physical ToU state, sync status and external change episodes."""

    def __init__(
        self,
        hass: HomeAssistant,
        mapping: InverterMapping,
        audit: AuditLog,
        expected: Callable[[], ToUProgram | None],
    ) -> None:
        self.hass = hass
        self.mapping = mapping
        self.entities = ToUEntities.from_mapping(mapping)
        self._audit = audit
        self._expected = expected
        self._tracker = ChangeTracker()
        self._field_of = observed_entities(mapping)
        self._definitions = catalog(mapping.capabilities.tou_slots)
        self.values: dict[str, Value | None] = {}
        self.program: ToUProgram | None = None
        self.report: SyncReport = compare(None, None)
        self.revision = 0
        self._own: dict[str, datetime] = {}  # entity -> until when a change is VoltEMS's own

    @callback
    def note_own_write(self, entity_id: str, now: datetime) -> None:
        """Mark a write VoltEMS just sent: its readback is not an external change (D-098)."""
        self._own[entity_id] = now + OWN_WRITE_WINDOW

    @property
    def open_episode(self) -> Episode | None:
        """Changes still being collected."""
        return self._tracker.open_episode

    @callback
    def async_start(self, entry: ConfigEntry) -> None:
        """Take the baseline and start listening; stops on entry unload."""
        now = dt_util.utcnow()
        self.values = observe(self.mapping, state_lookup(self.hass))
        for name, value in self.values.items():
            self._tracker.observe(now, name, value)
        self._refresh()
        entry.async_on_unload(
            async_track_state_change_event(self.hass, list(self._field_of), self._changed)
        )
        entry.async_on_unload(
            async_track_time_interval(
                self.hass, self._tick, TICK, name="voltems_tou", cancel_on_shutdown=True
            )
        )
        entry.async_on_unload(self._close_open)

    @callback
    def _changed(self, event: Event[EventStateChangedData]) -> None:
        name = self._field_of.get(event.data["entity_id"])
        field_mapping = self.mapping.fields.get(name) if name else None
        if name is None or field_mapping is None:
            return
        value = canonical_value(
            self._definitions[name], field_mapping, snapshot_of(event.data["new_state"])
        )
        if self.values.get(name) == value:
            return  # attribute-only update (e.g. republished options): nothing moved
        self.values[name] = value
        own_until = self._own.get(event.data["entity_id"])
        if own_until is not None and event.time_fired <= own_until:
            self._tracker.accept(name, value)
            self._refresh(changed=True)
            return
        closed = self._tracker.observe(event.time_fired, name, value)
        if closed is not None:
            self._log(closed)
        self._refresh(changed=True)

    @callback
    def _tick(self, now: datetime) -> None:
        closed = self._tracker.flush(now)
        if closed is not None:
            self._log(closed)
        self._refresh(changed=closed is not None)

    @callback
    def _close_open(self) -> None:
        """Log an unfinished episode on unload instead of losing it."""
        episode = self._tracker.open_episode
        if episode is not None:
            self._log(episode)

    @callback
    def async_expected_changed(self) -> None:
        """Re-compare after the expected program changed."""
        self._refresh(changed=True)

    def _log(self, episode: Episode) -> None:
        _LOGGER.info(
            "External ToU/control change: %s",
            {k: (d.before, d.after, d.transitions) for k, d in episode.changes.items()},
        )
        self._audit.async_add(episode_event(episode))

    @callback
    def _refresh(self, *, changed: bool = False) -> None:
        """Re-read the program; bump the revision and notify only when something moved."""
        program = read_program(state_lookup(self.hass), self.entities) if self.entities else None
        report = compare(self._expected(), program)
        if changed or (program, report) != (self.program, self.report):
            self.program, self.report = program, report
            self.revision += 1
            async_dispatcher_send(self.hass, SIGNAL_UPDATE)
