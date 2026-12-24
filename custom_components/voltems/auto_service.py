"""AUTO mode: recompute the plan on triggers and keep the adopted one (04, D-071, D-073).

With the control switch off (always in E4a) AUTO is the shadow mode: the plan, its reasons, the
compiled schedule and a manual instruction are shown and logged ("zapisałbym"), nothing is
written. Triggers: new prices, new forecast, every 15 minutes (SOC drift), settings and mode
changes. A new plan replaces the adopted one only when it is better by the hysteresis, the
battery drifted from the plan, or the settings changed.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, tzinfo
from functools import partial
import logging
import time
from typing import TYPE_CHECKING, Any, Final

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .audit.grace import IssueGrace
from .audit.model import AuditEvent, EventType, Severity
from .auto_plan import (
    Adopted,
    Computed,
    Prepared,
    adopt_reason,
    cheap_days_of,
    compute,
    plan_snapshot,
    prepare,
    preview_payload,
)
from .const import DOMAIN, OPT_AUTO, OPT_MODE, SIGNAL_UPDATE
from .executor.tou_writer import plan_field_writes
from .executor.write_order import WriteOrderError
from .plan_history import PlanHistory
from .planner.auto import Plan, PlannerSettings
from .planner.auto_settings import STORM_DOMAINS, AutoSettings
from .planner.inputs import (
    sale_phase,
)
from .planner.model import (
    DaySchedule,
    format_hmm,
    schedule_from_list,
    schedule_to_list,
)
from .schedule_context import ScheduleContext
from .stats.model import HourRecord, day_hours, grid_energy, sold_from_battery

if TYPE_CHECKING:
    from .coordinator import VoltemsRuntimeData

_LOGGER = logging.getLogger(__name__)

STORAGE_KEY: Final = "voltems.plan"
STORAGE_VERSION: Final = 1
REPLAN_EVERY: Final = timedelta(minutes=15)
SELL_HISTORY_DAYS: Final = 7
STORM_HINTS: Final = ("burz", "storm", "alert", "ostrzez", "ostrzeż", "warning", "imgw", "meteo")
MAX_STORM_CANDIDATES: Final = 300
PREVIEW_TTL: Final = timedelta(minutes=5)  # AUTO preview in Manual (D-125)
# D-155: AUTO sends its plan only while the last successful run is this recent (two missed
# 15-minute replans and it waits for a new one).
SEND_VALID_FOR: Final = 2 * REPLAN_EVERY + timedelta(minutes=5)
GRID_ESTIMATE_DAYS: Final = 3  # history for the grid energy in the battery (D-085)


def is_own_entity(hass: HomeAssistant, entity_id: str) -> bool:
    """Tell whether an entity belongs to VoltEMS: never a storm alert (it follows the plan)."""
    entry = er.async_get(hass).async_get(entity_id)
    return entry is not None and entry.platform == DOMAIN


@dataclass(frozen=True, slots=True)
class _Computed:
    """A plan made for now, before any adoption (shared by the run and the preview)."""

    ctx: ScheduleContext
    prepared: Prepared
    result: Computed
    timing: tuple[float, float, float]

    @property
    def plan(self) -> Plan:
        """The planner's plan."""
        return self.result.plan

    @property
    def schedule(self) -> DaySchedule:
        """The plan fitted into the inverter's slots."""
        return self.result.schedule


class AutoService:
    """Owns the adopted plan; read by the panel, the sensors and (E4b) the executor."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self.revision = 0
        self.error: str | None = None
        self.checked_at: datetime | None = None
        self.duration_ms: int | None = None  # planning + slot fitting of the last run
        self.timing: dict[str, int] = {}  # its parts (D-103)
        self.history = PlanHistory(hass)  # plan in force each hour (D-092)
        self.snapshot: dict[str, Any] | None = None  # adopted plan, for the panel
        self.schedule: DaySchedule | None = None
        self._expected_soc: dict[str, float] = {}
        self._settings_key: str | None = None
        self._issue = IssueGrace()  # a failure is logged only when it lasts (D-076)
        self._issue_timer: CALLBACK_TYPE | None = None
        self._data_ok = False
        # Last run that made or confirmed the adopted plan (in memory, D-155): a plan restored
        # after a restart or kept after a failed run is shown, but not sent.
        self.valid_at: datetime | None = None
        self._preview: tuple[tuple[Any, ...], datetime, dict[str, Any]] | None = None
        self._preview_schedule: DaySchedule | None = None
        self._unsub_storm: CALLBACK_TYPE | None = None
        self._debouncer: Debouncer[Any] = Debouncer(
            hass, _LOGGER, cooldown=10, immediate=True, function=self._async_run
        )

    # ── state ──────────────────────────────────────────────────────────

    @property
    def mode(self) -> str:
        """``manual`` or ``auto`` (persisted in the options)."""
        return str(self.entry.options.get(OPT_MODE, "manual"))

    @property
    def settings(self) -> AutoSettings:
        """Current AUTO settings."""
        return AutoSettings.from_dict(self.entry.options.get(OPT_AUTO))

    def sendable(self, now: datetime) -> bool:
        """Whether control may send the adopted schedule now (D-155).

        Only a plan made or confirmed by a successful run of this process, recently, with no
        failure since: after a restart, a failed run (no prices, no SOC) or a stalled planner
        the inverter keeps the last sent program rather than an old plan.
        """
        return (
            self.schedule is not None
            and self.error is None
            and self.valid_at is not None
            and now - self.valid_at <= SEND_VALID_FOR
        )

    @property
    def runtime(self) -> VoltemsRuntimeData:
        """Runtime objects of the entry (set once setup finished)."""
        runtime: VoltemsRuntimeData = self.entry.runtime_data
        return runtime

    async def async_load(self) -> None:
        """Restore the last adopted plan (shown right after a restart) and the plan history."""
        await self.history.async_load()
        raw = await self._store.async_load()
        if not raw:
            return
        try:
            self.snapshot = dict(raw["snapshot"])
            self.schedule = schedule_from_list(raw["schedule"])
            self._expected_soc = {str(k): float(v) for k, v in raw.get("expected_soc", {}).items()}
            self._settings_key = raw.get("settings_key")
        except KeyError, TypeError, ValueError:
            _LOGGER.warning("Stored AUTO plan is invalid; a new one will be made")
            self.snapshot, self.schedule, self._expected_soc = None, None, {}

    async def _async_save(self) -> None:
        if self.snapshot is None or self.schedule is None:
            return
        await self._store.async_save(
            {
                "snapshot": self.snapshot,
                "schedule": schedule_to_list(self.schedule),
                "expected_soc": self._expected_soc,
                "settings_key": self._settings_key,
            }
        )

    # ── triggers ───────────────────────────────────────────────────────

    @callback
    def async_start(self) -> None:
        """Listen to the triggers; everything stops on entry unload."""
        runtime = self.runtime
        unsubs: list[CALLBACK_TYPE] = [
            runtime.coordinator.async_add_listener(self._on_data),
            runtime.prices.async_add_listener(self._trigger),
            runtime.forecast.async_add_listener(self._trigger),
            runtime.full_charge.async_add_listener(self._trigger),
            async_track_time_interval(
                self.hass, self._tick, REPLAN_EVERY, name="voltems_auto", cancel_on_shutdown=True
            ),
        ]
        for unsub in unsubs:
            self.entry.async_on_unload(unsub)
        self.entry.async_on_unload(self._debouncer.async_shutdown)
        self.entry.async_on_unload(self._cancel_issue_timer)
        self.entry.async_on_unload(self._unwatch_storm)
        self._watch_storm()
        self._trigger()

    @callback
    def _watch_storm(self) -> None:
        """Replan when the storm entity turns on or off (D-146)."""
        self._unwatch_storm()
        entity = self.settings.storm_entity
        if entity is not None:
            self._unsub_storm = async_track_state_change_event(self.hass, entity, self._on_storm)

    @callback
    def _unwatch_storm(self) -> None:
        if self._unsub_storm is not None:
            self._unsub_storm()
            self._unsub_storm = None

    @callback
    def _on_storm(self, event: Event[EventStateChangedData]) -> None:
        old, new = event.data["old_state"], event.data["new_state"]
        if (old.state if old else None) != (new.state if new else None):
            self._trigger()

    def storm_active(self) -> bool:
        """Tell whether the storm reserve applies now: its entity is on (unknown = off)."""
        entity = self.settings.storm_entity
        state = self.hass.states.get(entity) if entity is not None else None
        return state is not None and state.state == "on"

    def storm_candidates(self) -> list[dict[str, str | bool]]:
        """On/off entities for the storm reserve, likely alerts first and flagged (D-146)."""
        found: list[dict[str, str | bool]] = [
            {
                "entity_id": s.entity_id,
                "name": s.name,
                "suggested": any(h in f"{s.entity_id} {s.name}".lower() for h in STORM_HINTS),
            }
            for domain in STORM_DOMAINS
            for s in self.hass.states.async_all(domain)
            if not is_own_entity(self.hass, s.entity_id)
        ]
        found.sort(key=lambda c: (not c["suggested"], str(c["name"]).lower()))
        return found[:MAX_STORM_CANDIDATES]

    @callback
    def _trigger(self) -> None:
        if self.mode == "auto":
            self.hass.async_create_task(self._debouncer.async_call())

    @callback
    def _on_data(self) -> None:
        """Replan as soon as inverter data comes back (e.g. a few minutes after a restart).

        Only on the transition to OK while the last run lacked the SOC; the coordinator updates
        every few seconds, so anything else would replan far too often.
        """
        ok = self.runtime.coordinator.data.status.value == "ok"
        recovered = ok and not self._data_ok
        self._data_ok = ok
        if recovered and self.error == "soc_unknown":
            self._trigger()

    @callback
    def _tick(self, _now: datetime) -> None:
        self._trigger()

    async def async_request(self) -> None:
        """Replan now (settings or mode changed)."""
        await self._debouncer.async_call()

    async def async_set_mode(self, mode: str) -> None:
        """Switch Manual / AUTO (shadow while control is off)."""
        if mode not in ("manual", "auto"):
            msg = f"unknown mode {mode}"
            raise ValueError(msg)
        self.hass.config_entries.async_update_entry(
            self.entry, options={**self.entry.options, OPT_MODE: mode}
        )
        self.runtime.controls.mode = mode
        self._observe_issue()  # leaving AUTO drops a pending failure
        self._audit(
            EventType.CONTROL_CHANGE, "mode_changed", {"mode": mode}, severity=Severity.INFO
        )
        self._notify()
        if mode == "auto":
            await self.async_request()

    async def async_set_settings(self, settings: AutoSettings) -> None:
        """Store AUTO settings and replan."""
        self.hass.config_entries.async_update_entry(
            self.entry, options={**self.entry.options, OPT_AUTO: settings.to_dict()}
        )
        self._watch_storm()
        await self.async_request()

    # ── planning ───────────────────────────────────────────────────────

    def cheap_days(self, days: Iterable[date]) -> set[date]:
        """Days of ``days`` wholly in one zone of a multi-zone tariff (D-086)."""
        return cheap_days_of(ScheduleContext(self.hass, self.entry, self.runtime).inputs, days)

    async def _async_history(
        self, now: datetime, tz: tzinfo, soc: float | None, capacity_kwh: float
    ) -> tuple[float, int]:
        """Grid energy in the battery now (D-085, D-087) and today's sale window phase (D-088).

        Both from the hours of the last 3 days, the open ones included.
        """
        days = await self.runtime.stats.async_recent_days(GRID_ESTIMATE_DAYS, now)
        today: list[HourRecord] = days[-1]
        local = now.astimezone(tz)
        now_index = sum(1 for start in day_hours(local.date(), tz) if start <= now) - 1
        phase = sale_phase([sold_from_battery(h) for h in today], now_index)
        if soc is None:
            return 0.0, phase
        grid = grid_energy(hour for day in days for hour in day)
        return min(grid, capacity_kwh * soc / 100), phase

    async def _async_compute(self, now: datetime) -> _Computed | tuple[str, str]:
        """Plan and fit the schedule for now; nothing is adopted, logged or announced.

        Shared by the AUTO run and the preview in Manual (D-125). Returns the outcome, or the
        error code (and a detail) of what stopped it. The planning itself is ``auto_plan``
        (pure, shared with the simulator, D-148); only the statistics come from here.
        """
        try:
            ctx = ScheduleContext(self.hass, self.entry, self.runtime)
            auto = self.settings
        except (KeyError, TypeError, ValueError) as err:
            return "invalid_settings", str(err)
        inputs = replace(ctx.inputs, now=now)
        prepared = prepare(
            inputs,
            auto,
            storm=self.storm_active(),
            full=self.runtime.full_charge.demand(now, self._full_window_start()),
        )
        started = time.perf_counter()
        grid_kwh, phase = await self._async_history(
            now, inputs.tz, inputs.soc, prepared.settings.capacity_kwh
        )
        history_done = time.perf_counter()
        result = await self.hass.async_add_executor_job(
            partial(compute, inputs, prepared, grid_kwh=grid_kwh, phase=phase)
        )
        if isinstance(result, tuple):
            return result
        return _Computed(
            ctx=ctx,
            prepared=prepared,
            result=result,
            timing=(started, history_done, result.planned_at),
        )

    async def _async_run(self) -> None:
        if self.mode != "auto":
            return
        now = dt_util.utcnow()
        self.checked_at = now
        asked = self._request_key()
        computed = await self._async_compute(now)
        if self._request_key() != asked:
            # Settings, mode or storm changed while planning (D-155): the result answers an
            # old question. Never adopted; the change itself asks for a new run.
            self._trigger()
            return
        if isinstance(computed, tuple):
            self._fail(*computed)
            return
        self._record_timing(*computed.timing)
        inputs = computed.ctx.inputs
        reason, gain = self._adopt_reason(
            computed.plan,
            computed.schedule,
            settings=computed.prepared.settings,
            signature=computed.prepared.signature,
            soc=inputs.soc,
            tz=inputs.tz,
            v_term=computed.result.v_term,
        )
        self.error = None
        self.valid_at = now
        self._observe_issue()
        if reason is None:
            self._record_hour(now, inputs.soc)
            self.revision += 1
            self._notify()
            return
        self._adopt(computed, reason=reason, gain=gain)
        await self._async_save()
        self._record_hour(now, inputs.soc)
        self._shadow_write(computed.ctx, computed.schedule)
        self._notify()

    async def async_preview(self) -> dict[str, Any]:
        """Plan what AUTO would do now, without adopting it (Manual only, D-125).

        No adoption, plan history, log entry, notification or control: the panel compares it
        with the Manual draft. A plan is cached for ``PREVIEW_TTL`` within the same hour and
        inputs; an error is not (it is usually a reading that comes back in minutes).
        """
        if self.mode == "auto":
            return {"status": "auto"}
        now = dt_util.utcnow()
        runtime = self.runtime
        key = (
            now.replace(minute=0, second=0, microsecond=0),
            runtime.prices.revision,
            runtime.forecast.revision,
            repr(self.settings),
        )
        cached = self._preview
        if cached is not None and cached[0] == key and now - cached[1] < PREVIEW_TTL:
            return cached[2]
        computed = await self._async_compute(now)
        if isinstance(computed, tuple):
            # Not cached: a missing reading (e.g. SOC right after a restart) passes in minutes.
            self._preview = None
            return {"status": "error", "error": computed[0], "computed_at": now.isoformat()}
        preview = preview_payload(computed.result, self.settings, now)
        self._preview_schedule = computed.schedule
        self._preview = (key, now, preview)
        return preview

    @property
    def preview_schedule(self) -> DaySchedule | None:
        """Schedule of the last preview (for its estimate)."""
        return self._preview_schedule

    def _record_timing(self, started: float, history_done: float, planned_done: float) -> None:
        """Where the time goes on HA (D-103): statistics, the DP, slot merging."""
        done = time.perf_counter()
        self.duration_ms = round((done - started) * 1000)
        self.timing = {
            "history_ms": round((history_done - started) * 1000),
            "plan_ms": round((planned_done - history_done) * 1000),
            "fit_ms": round((done - planned_done) * 1000),
        }
        _LOGGER.debug("AUTO plan computed in %d ms %s", self.duration_ms, self.timing)

    def _adopt_reason(  # noqa: PLR0913
        self,
        plan: Plan,
        schedule: DaySchedule,
        *,
        settings: PlannerSettings,
        signature: str,
        soc: float | None,
        tz: tzinfo,
        v_term: float,
    ) -> tuple[str | None, float | None]:
        adopted = (
            Adopted(self.schedule, self._settings_key, self._expected_soc)
            if self.schedule is not None and self.snapshot is not None
            else None
        )
        return adopt_reason(
            adopted,
            plan,
            schedule,
            settings=settings,
            signature=signature,
            soc=soc,
            tz=tz,
            v_term=v_term,
            hysteresis_pln=self.settings.hysteresis_pln,
        )

    def _adopt(self, computed: _Computed, *, reason: str, gain: float | None) -> None:
        plan = computed.plan
        self.schedule = computed.schedule
        self._settings_key = computed.prepared.signature
        self._expected_soc = computed.result.expected_soc()
        self.snapshot = plan_snapshot(computed.result, reason=reason, gain=gain)
        self.revision += 1
        self._audit(
            EventType.PLAN,
            "auto_plan_adopted",
            {"reason": reason, "cost": round(plan.cost, 2), "gain": self.snapshot["gain_pln"]},
            details={
                "notes": list(plan.notes),
                "merges": computed.result.merges,
                "loss_pln": round(computed.result.loss, 2),
                "duration_ms": self.duration_ms,
                **self.timing,
            },
        )

    @callback
    def _record_hour(self, now: datetime, soc: float | None) -> None:
        """Remember the adopted plan's entry for the running hour (once per hour, D-092)."""
        if self.snapshot is None:
            return
        start = now.replace(minute=0, second=0, microsecond=0)
        key = start.isoformat()
        planned = next((h for h in self.snapshot["hours"] if h.get("start") == key), None)
        if planned is not None:
            self.history.record(start, planned, soc, now)

    def _shadow_write(self, ctx: ScheduleContext, schedule: DaySchedule) -> None:
        """Log what would be written (E4a: control is off, nothing is)."""
        if self.runtime.control.enabled:
            return  # with control on the plan is really sent (D-139)
        result, _ = ctx.compile(schedule)
        entities = self.runtime.tou.entities
        if result.program is None or ctx.physical is None or entities is None:
            return
        try:
            writes = plan_field_writes(ctx.physical, result.program, entities)
        except WriteOrderError:
            return
        if writes:
            self._audit(
                EventType.SHADOW_WRITE,
                "auto_shadow_write",
                {"writes": len(writes)},
                details={"program": [format_hmm(t) for t in result.program.times]},
            )

    def _request_key(self) -> tuple[Any, ...]:
        """Return what a run plans for besides the data: a change makes its result stale."""
        return (self.mode, repr(self.entry.options.get(OPT_AUTO)), self.storm_active())

    def _fail(self, code: str, detail: str = "") -> None:
        self.valid_at = None
        if code != self.error:
            _LOGGER.info("AUTO plan not made: %s %s", code, detail)
        self.error = code
        self._observe_issue()
        self.revision += 1
        self._notify()

    @callback
    def _on_issue_timer(self, _now: datetime) -> None:
        """Grace over: replan first, the remembered failure may be gone (data came back)."""
        self._issue_timer = None
        if self.mode == "auto":
            self.hass.async_create_task(self._debouncer.async_call())  # the run observes
        else:
            self._observe_issue()

    @callback
    def _observe_issue(self) -> None:
        """Log (and so notify) a failure only once it outlasts the grace period."""
        now = dt_util.utcnow()
        code = self._issue.observe(self.error if self.mode == "auto" else None, now)
        if code is not None:
            self._audit(
                EventType.DATA_ISSUE, "auto_plan_failed", {"code": code}, severity=Severity.WARNING
            )
        remaining = self._issue.remaining(now)
        if remaining is None:
            self._cancel_issue_timer()
        elif self._issue_timer is None:
            self._issue_timer = async_call_later(self.hass, remaining, self._on_issue_timer)

    @callback
    def _cancel_issue_timer(self) -> None:
        if self._issue_timer is not None:
            self._issue_timer()
            self._issue_timer = None

    def _audit(
        self,
        kind: EventType,
        key: str,
        params: dict[str, Any],
        *,
        details: dict[str, Any] | None = None,
        severity: Severity = Severity.INFO,
    ) -> None:
        self.runtime.audit.async_add(
            AuditEvent(dt_util.utcnow(), kind, severity, key, params, details or {})
        )

    def _notify(self) -> None:
        async_dispatcher_send(self.hass, SIGNAL_UPDATE)

    def view(self) -> dict[str, Any]:
        """Panel payload of the AUTO state."""
        return {
            "mode": self.mode,
            "settings": self.settings.to_dict(),
            "error": self.error,
            "checked_at": self.checked_at.isoformat() if self.checked_at else None,
            "revision": self.revision,
            "duration_ms": self.duration_ms,
            "timing": self.timing,
            "plan": self.snapshot,
            "reserve_available": self._reserve_available(),
            "storm_active": self.storm_active(),
            "full_charge": self.runtime.full_charge.view(dt_util.utcnow()),
        }

    def _full_window_start(self) -> datetime | None:
        """Start of the periodic full charge in the adopted plan (D-168)."""
        window = (self.snapshot or {}).get("full_window")
        return datetime.fromisoformat(window[0]) if window else None

    def _reserve_available(self) -> bool:
        """Tell whether the tariff has several zones, so cheap days exist (setting shown)."""
        tariff = self.runtime.prices.tariff
        return tariff is not None and len(tariff.tariff.zones) > 1
