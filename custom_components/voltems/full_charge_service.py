"""Remembers when the battery was last held full and says when it is due again (D-168).

The SOC is read once a minute from the coordinator, whatever the settings: turning the periodic
full charge on later starts from real history. On start the recorder statistics fill in the time
before VoltEMS (or while it was off), so a full battery of last week counts from the first day.

AUTO asks for ``demand`` and plans the charge itself; nothing here writes to the inverter. In
Manual the program is the user's, so an overdue full charge is only reported (once per deadline).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
import logging
from typing import TYPE_CHECKING, Any, Final, Literal

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .audit.model import AuditEvent, EventType, Severity
from .planner.full_charge import (
    KEEP,
    FullDemand,
    History,
    Run,
    Status,
    demand,
    runs_from_rows,
    status,
)

if TYPE_CHECKING:
    from .coordinator import VoltemsRuntimeData

_LOGGER = logging.getLogger(__name__)

STORAGE_KEY: Final = "voltems.full_charge"
STORAGE_VERSION: Final = 1
SAMPLE_EVERY: Final = timedelta(minutes=1)
SAVE_DELAY: Final = 300  # seconds; well under MAX_GAP, so a crash does not end a run
# 5-minute statistics are kept 10 days by default; older time has only hourly ones.
FINE_DAYS: Final = timedelta(days=9)
# AUTO plans the charge before the deadline; a day later something keeps it from finishing.
AUTO_GRACE: Final = timedelta(days=1)


class FullChargeService:
    """Owns the history of full-battery runs."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.history = History()
        self.ready = False  # history known: nothing is due before that
        self._reported: str | None = None  # deadline (ISO) already reported as missed
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self._listeners: list[Callable[[], None]] = []

    @property
    def runtime(self) -> VoltemsRuntimeData:
        """Runtime objects of the entry."""
        runtime: VoltemsRuntimeData = self.entry.runtime_data
        return runtime

    # ── storage ────────────────────────────────────────────────────────

    async def async_load(self) -> None:
        """Restore the history; a damaged file means starting from the statistics again."""
        try:
            raw = await self._store.async_load()
        except Exception:
            _LOGGER.warning("Full charge history unreadable; starting again", exc_info=True)
            raw = None
        self.history = History.from_dict(raw)
        # A restart goes on at once: AUTO must not drop a charge under way until the statistics
        # are read. Only the first start waits for them.
        self.ready = isinstance(raw, dict)
        reported = raw.get("reported") if isinstance(raw, dict) else None
        self._reported = reported if isinstance(reported, str) else None

    def _as_dict(self) -> dict[str, Any]:
        return {**self.history.to_dict(), "reported": self._reported}

    async def async_flush(self) -> None:
        """Write pending changes now (entry unload)."""
        await self._store.async_save(self._as_dict())

    # ── lifecycle ──────────────────────────────────────────────────────

    @callback
    def async_start(self) -> CALLBACK_TYPE:
        """Sample the SOC and read the past; returns the unsubscribe callback."""
        self._sample(dt_util.utcnow())
        unsub = async_track_time_interval(
            self.hass, self._sample, SAMPLE_EVERY, name="voltems_full_charge"
        )
        task = self.hass.async_create_background_task(self.async_backfill(), "voltems_full_charge")

        @callback
        def _stop() -> None:
            unsub()
            task.cancel()

        return _stop

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Call ``listener`` when the history is read and when a full charge completes."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    def _changed(self) -> None:
        for listener in list(self._listeners):
            listener()

    async def async_backfill(self) -> None:
        """Add the runs found in the recorder statistics; without them the history is as is."""
        try:
            past = await self._async_past(dt_util.utcnow())
        except Exception:
            _LOGGER.warning("SOC statistics unavailable for the full charge", exc_info=True)
            past = ()
        self.history = self.history.with_past(past)
        self.ready = True
        self._store.async_delay_save(self._as_dict, SAVE_DELAY)
        self._changed()

    async def _async_past(self, now: datetime) -> tuple[Run, ...]:
        soc = self.runtime.coordinator.mapping.fields.get("battery_soc")
        if soc is None or "recorder" not in self.hass.config.components:
            return ()
        # Imported lazily: recorder is an after_dependency, not a hard requirement.
        from homeassistant.components.recorder import get_instance  # noqa: PLC0415
        from homeassistant.components.recorder.statistics import (  # noqa: PLC0415
            statistics_during_period,
        )

        entity_id = soc.entity_id
        fine = (now - FINE_DAYS).replace(minute=0, second=0, microsecond=0)

        def _query() -> tuple[Run, ...]:
            runs: list[Run] = []
            spans: tuple[tuple[datetime, datetime, Literal["hour", "5minute"]], ...] = (
                (now - KEEP, fine, "hour"),
                (fine, now, "5minute"),
            )
            for start, end, period in spans:
                rows = statistics_during_period(
                    self.hass, start, end, {entity_id}, period, None, {"min"}
                )
                runs.extend(runs_from_rows(rows.get(entity_id, [])))
            return tuple(runs)

        past: tuple[Run, ...] = await get_instance(self.hass).async_add_executor_job(_query)
        return past

    # ── sampling ───────────────────────────────────────────────────────

    @callback
    def _sample(self, now: datetime) -> None:
        state = self.runtime.coordinator.data.read.state
        before = self.history
        was = self.status(now)
        self.history = before.observe(state.battery_soc if state is not None else None, now)
        if self.history != before:
            self._store.async_delay_save(self._as_dict, SAVE_DELAY)
        if not self.ready:
            return
        settings = self.runtime.auto.settings
        is_full = self.status(now).progress_h >= settings.full_hours
        if is_full and was.progress_h < settings.full_hours:
            self._completed(now, was)
        elif settings.full_enabled:
            self._report_missed(now)

    def _completed(self, now: datetime, was: Status) -> None:
        """Log a full charge that was due (not every sunny day) and let AUTO replan."""
        settings = self.runtime.auto.settings
        if not settings.full_enabled:
            return
        planned = (self.runtime.auto.snapshot or {}).get("full_window")
        if now >= was.due or (self.runtime.auto.mode == "auto" and planned):
            self._audit(now, "full_charge_done", {"hours": settings.full_hours}, Severity.INFO)
        self._changed()

    def _report_missed(self, now: datetime) -> None:
        """Log (and so notify) a missed deadline once."""
        current = self.status(now)
        if current.last_full is None:
            # Never seen full: "due now" moves with the clock, report it only once.
            key, late = "unknown", True
        else:
            key = current.due.isoformat()
            grace = AUTO_GRACE if self.runtime.auto.mode == "auto" else timedelta()
            late = now >= current.due + grace
        if not late or key == self._reported or current.progress_h > 0:
            return
        if current.last_full is None and self.runtime.auto.mode == "auto":
            return  # AUTO plans it now; there is no missed deadline to report
        self._reported = key
        self._store.async_delay_save(self._as_dict, SAVE_DELAY)
        self._audit(
            now,
            "full_charge_overdue",
            {"days": self.runtime.auto.settings.full_days},
            Severity.WARNING,
        )

    def _audit(self, now: datetime, key: str, params: dict[str, Any], severity: Severity) -> None:
        self.runtime.audit.async_add(AuditEvent(now, EventType.PLAN, severity, key, params))

    # ── reading ────────────────────────────────────────────────────────

    def status(self, now: datetime) -> Status:
        """Last full charge, deadline and progress with the current settings."""
        settings = self.runtime.auto.settings
        return status(self.history, settings.full_days, settings.full_hours, now)

    def demand(self, now: datetime, keep: datetime | None) -> FullDemand | None:
        """Full charge for AUTO to plan; None when off, not known yet or just done."""
        settings = self.runtime.auto.settings
        if not settings.full_enabled or not self.ready:
            return None
        return demand(self.status(now), settings.full_hours, keep)

    def view(self, now: datetime) -> dict[str, Any] | None:
        """Panel payload; None until the history is known."""
        if not self.ready:
            return None
        current = self.status(now)
        return {
            "last_full": current.last_full.isoformat() if current.last_full else None,
            "due": current.due.isoformat() if current.last_full else None,
            "overdue": current.last_full is None or now >= current.due,
            "progress_h": round(current.progress_h, 2),
        }
