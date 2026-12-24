"""Main loop (E1 scope): keep a fresh ``InverterState`` and mapping health.

Listens only to the mapped entities (D-028), throttled, plus a 60 s tick: freshness (D-029) must
be re-evaluated even when nothing changes. Read-only: never calls services.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
import logging
from typing import TYPE_CHECKING, Final

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .adapter.mapping import (
    EntitySnapshot,
    Features,
    FieldStatus,
    InverterMapping,
    features,
    validate,
)
from .adapter.reader import IssueCode, ReadIssue, ReadResult, read_state
from .adapter.signs import SignVerdict, SignWatch, check_signs
from .audit.log import AuditLog

if TYPE_CHECKING:
    from .audit.backup import BackupStore
    from .audit.notify import Notifier
    from .auto_service import AutoService
    from .executor.control import ControlService
    from .executor.snapshot import SnapshotStore
    from .full_charge_service import FullChargeService
    from .stats.service import StatsService
from .const import DOMAIN, ISSUE_SIGN_PREFIX, SIGNAL_UPDATE
from .data.forecast_service import ForecastService
from .data.price_service import PriceService
from .executor.monitor import ToUMonitor
from .ha_adapter import state_lookup
from .planner.schedule_store import ScheduleStore
from .setup_logic import BatterySettings
from .today import TodaySummary, async_statistics_changes, combine, day_counter_values

_LOGGER = logging.getLogger(__name__)

TICK: Final = timedelta(seconds=60)
STATISTICS_REFRESH: Final = timedelta(minutes=5)  # short-term statistics: every 5 minutes
STATE_CHANGE_COOLDOWN: Final = 2.0  # seconds; sources publish every few seconds

# Field statuses that mean "the configuration is wrong" rather than "data is missing right now".
_CONFIG_STATUSES: Final = frozenset(
    {
        FieldStatus.MISSING,
        FieldStatus.WRONG_UNIT,
        FieldStatus.WRONG_DOMAIN,
        FieldStatus.UNKNOWN_OPTIONS,
        FieldStatus.MISSING_POLARITY,
    }
)


class Status(StrEnum):
    """Overall status exposed by ``sensor.voltems_status`` (states translated via i18n)."""

    OK = "ok"
    STALE = "stale"
    DATA_UNAVAILABLE = "data_unavailable"
    MAPPING_ERROR = "mapping_error"


def status_of(result: ReadResult) -> Status:
    """Most actionable status first: a broken mapping beats missing data beats stale data."""
    if result.ok:
        return Status.OK
    codes = {issue.code for issue in result.issues}
    if any(issue.status in _CONFIG_STATUSES for issue in result.issues):
        return Status.MAPPING_ERROR
    if codes - {IssueCode.STALE}:
        return Status.DATA_UNAVAILABLE
    return Status.STALE


def describe_issue(issue: ReadIssue) -> str:
    """Compact, language-neutral issue description for attributes and logs."""
    parts = [issue.code.value]
    if issue.field:
        parts.append(issue.field)
    if issue.status:
        parts.append(issue.status.value)
    return ":".join(parts)


@dataclass(frozen=True, slots=True)
class VoltemsData:
    """Snapshot published to entities (and later to the panel)."""

    read: ReadResult
    status: Status
    features: Features
    field_statuses: Mapping[str, FieldStatus]
    today: TodaySummary | None = None


@dataclass(slots=True)
class ControlState:
    """Mode and master switch, shared by the entities and the panel (locked in E1, D-027)."""

    mode: str = "manual"
    control_enabled: bool = False


class VoltemsCoordinator(DataUpdateCoordinator[VoltemsData]):
    """Recompute the snapshot on mapped-entity changes (throttled) and every minute."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, mapping: InverterMapping) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name="voltems",
            update_interval=TICK,
            always_update=False,
            request_refresh_debouncer=Debouncer(
                hass, _LOGGER, cooldown=STATE_CHANGE_COOLDOWN, immediate=False
            ),
        )
        self.mapping = mapping
        self._last_status: Status | None = None
        self._statistics: Mapping[str, float | None] = {}
        self._statistics_key: tuple[datetime, frozenset[str]] | None = None
        self._statistics_at: datetime | None = None
        self._signs = SignWatch()

    @property
    def watched_entities(self) -> list[str]:
        """Entity ids whose changes trigger a refresh (only the mapped ones)."""
        return sorted({fm.entity_id for fm in self.mapping.fields.values()})

    @callback
    def async_start(self) -> None:
        """Subscribe to state changes of mapped entities; unsubscribed on entry unload."""

        @callback
        def _changed(_event: Event[EventStateChangedData]) -> None:
            self.hass.async_create_task(self.async_request_refresh())

        self.config_entry.async_on_unload(
            async_track_state_change_event(self.hass, self.watched_entities, _changed)
        )
        # The panel subscribes to a hass-wide signal, so it survives entry reloads.
        self.config_entry.async_on_unload(
            self.async_add_listener(lambda: async_dispatcher_send(self.hass, SIGNAL_UPDATE))
        )

    async def _async_today(
        self, now: datetime, lookup: Callable[[str], EntitySnapshot | None]
    ) -> TodaySummary:
        """Daily counters first; statistics only for values they cannot provide (D-035)."""
        since = dt_util.start_of_local_day(dt_util.as_local(now))
        day = day_counter_values(self.mapping, lookup, since)
        missing = frozenset(attr for attr, value in day.items() if value is None)
        if not missing:
            return combine(since, day, {})
        key = (since, missing)
        due = (
            self._statistics_key != key
            or self._statistics_at is None
            or now - self._statistics_at >= STATISTICS_REFRESH
        )
        if due:
            try:
                self._statistics = await async_statistics_changes(
                    self.hass, self.mapping, since, missing
                )
            except Exception:
                # Recorder problems must never stop the main loop; show "—" instead.
                _LOGGER.debug("Statistics for today unavailable", exc_info=True)
                self._statistics = {}
            self._statistics_key = key
            self._statistics_at = now
        return combine(since, day, self._statistics)

    async def _async_update_data(self) -> VoltemsData:
        lookup = state_lookup(self.hass)
        now = dt_util.utcnow()
        result = read_state(self.mapping, lookup, now)
        statuses = validate(self.mapping, lookup)
        data = VoltemsData(
            read=result,
            status=status_of(result),
            features=features(self.mapping, statuses),
            field_statuses=statuses,
            today=await self._async_today(now, lookup),
        )
        if data.status is not self._last_status:
            # Fail-closed transitions are logged once, not on every refresh.
            log = _LOGGER.info if data.status is Status.OK else _LOGGER.warning
            log(
                "VoltEMS data status: %s %s",
                data.status.value,
                [describe_issue(i) for i in result.issues],
            )
            self._last_status = data.status
        if result.state is not None:
            self._check_signs(result)
        return data

    def _check_signs(self, result: ReadResult) -> None:
        """Raise or clear the Repairs issue of a reversed power sign (D-158)."""
        s = result.state
        assert s is not None
        verdict = check_signs(s.pv_power_w, s.grid_power_w, s.battery_power_w, s.load_power_w)
        if not self._signs.observe(verdict):
            return
        for reversed_ in (SignVerdict.GRID_REVERSED, SignVerdict.BATTERY_REVERSED):
            issue_id = f"{ISSUE_SIGN_PREFIX}{reversed_.value}"
            if self._signs.suspected is reversed_:
                _LOGGER.warning("VoltEMS: %s power sign looks reversed", reversed_.value)
                ir.async_create_issue(
                    self.hass,
                    DOMAIN,
                    issue_id,
                    is_fixable=False,
                    severity=ir.IssueSeverity.WARNING,
                    translation_key=issue_id,
                )
            else:
                ir.async_delete_issue(self.hass, DOMAIN, issue_id)


@dataclass(frozen=True, slots=True)
class VoltemsRuntimeData:
    """Per-entry runtime objects (``entry.runtime_data``)."""

    coordinator: VoltemsCoordinator
    version: str | None
    controls: ControlState
    battery: BatterySettings
    prices: PriceService
    forecast: ForecastService
    audit: AuditLog
    tou: ToUMonitor
    schedule: ScheduleStore
    auto: AutoService
    notifier: Notifier
    backups: BackupStore
    stats: StatsService
    snapshots: SnapshotStore
    control: ControlService
    full_charge: FullChargeService


type VoltemsConfigEntry = ConfigEntry[VoltemsRuntimeData]
