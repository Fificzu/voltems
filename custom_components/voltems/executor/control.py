"""Inverter control: enable/disable, send, write preview, repair (E4b prepared, D-098).

Everything physical goes through one guard whose sink is ``production_sink``: a dry run until
writes are unlocked (D-095). With control off (always, until E4b) nothing here writes; the
write preview and the reasons why sending is blocked work regardless, so the user can check
"black on white" what would be sent.

Order of a send: ToU transaction to the target program, then the global fields of the current
hour. The target is the AUTO schedule in AUTO mode, else the Manual draft; the safe profile
(D-060) is Normal operation all day, without grid charging.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from enum import StrEnum
import logging
from typing import TYPE_CHECKING, Any, Final

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_change,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from ..adapter.mapping import UNAVAILABLE_STATES, EntitySnapshot, InverterMapping
from ..adapter.preset import PresetError, load_preset
from ..adapter.reader import GridState, grid_state
from ..adapter.tou import ToUEntities, writable_entities
from ..audit.model import AuditEvent, EventType, Severity
from ..ha_adapter import state_lookup
from ..planner.compiler import compile_runtime
from ..planner.model import DaySchedule, Mode, RuntimeState, ToUProgram, WorkMode
from ..planner.schedule_store import AppliedSchedule
from ..planner.settings import flat_schedule
from ..schedule_context import ScheduleContext
from .auto_send import AutoSend, differing_hours
from .auto_send import decide as decide_auto_send
from .checklist import (
    MANUAL_ITEMS,
    Blocker,
    CheckItem,
    ChecklistInputs,
    Item,
    blockers_of,
    build_checklist,
)
from .guard import (
    WRITES_UNLOCKED,
    Guard,
    GuardEvent,
    Rejection,
    TransactionLock,
    WriteRequest,
    WriteSink,
    production_sink,
)
from .preview import runtime_calls, tou_calls
from .probe import (
    HOLD_CHOICES,
    ProbePlan,
    ProbePlanError,
    ProbeResult,
    ProbeRunner,
    ProbeStatus,
    confirms,
    plan_probe,
    probe_fields,
)
from .reconcile import RepairDecision, RepairOutcome, RepairPolicy, SyncStatus
from .runtime import (
    RuntimeApplier,
    RuntimePlanError,
    RuntimeStatus,
    effective_state,
    plan_runtime_writes,
    with_day_constants,
)
from .tou_writer import ToUWriter, TxnResult, TxnStatus, plan_field_writes
from .verification import Verification, missing, record
from .write_order import WriteOrderError

if TYPE_CHECKING:
    from ..coordinator import VoltemsRuntimeData

_LOGGER = logging.getLogger(__name__)

STORAGE_KEY: Final = "voltems.control"
STORAGE_VERSION: Final = 1
# An unknown grid state blocks writes at once but is reported only when it lasts: the source
# entities are unavailable for a minute or two after every HA restart (D-144).
GRID_UNKNOWN_GRACE: Final = timedelta(minutes=5)
QUIET: Final = timedelta(minutes=15)  # no external changes before control may start (D-094)
TICK: Final = timedelta(seconds=60)
HOUR_TICK_SECOND: Final = 1  # the hourly check runs at XX:00:01 (globals on time)
# A test write held over a restart is restored once its entity reads again; entities come
# back a minute or two after a start, this long at most (D-160).
PENDING_PROBE_WAIT: Final = timedelta(minutes=10)
# Switching control off or unloading the entry waits this long for a running check or
# transaction: cut off in the middle, its remaining writes and its rollback were refused,
# leaving a program neither old nor new (20.12 review).
DISABLE_WAIT: Final = 30.0
UNLOAD_WAIT: Final = 60.0
# One lock per entry across reloads: a transaction that outlives its service (the wait timed
# out) still blocks the new service's writes.
_LOCKS_KEY: Final = "voltems_txn_locks"


def _shared_lock(hass: HomeAssistant, entry_id: str) -> TransactionLock:
    locks: dict[str, TransactionLock] = hass.data.setdefault(_LOCKS_KEY, {})
    return locks.setdefault(entry_id, TransactionLock())


def mapping_signature(mapping: InverterMapping) -> list[list[str]]:
    """Return the writable entities of a mapping, comparable after a JSON round trip."""
    return sorted([name, entity_id] for entity_id, name in writable_entities(mapping).items())


class TargetKind(StrEnum):
    """What a preview or a send aims at."""

    SEND = "send"  # the AUTO schedule (AUTO mode) or the Manual draft
    SAFE = "safe"  # safe profile, loaded when control is switched off
    # What is in force: the AUTO schedule, or in Manual the last sent schedule (never the
    # draft: editing it must not reach the inverter before "Wyślij", D-114).
    ACTIVE = "active"


@dataclass(frozen=True, slots=True)
class Target:
    """A schedule compiled to what the inverter should hold now."""

    source: str  # "auto" | "manual" | "safe"
    schedule: DaySchedule | None
    program: ToUProgram | None
    state: RuntimeState | None  # global fields of the current hour (sell stop applied)
    # Set when the current hour is a sale whose stop SOC is reached (D-155): (local hour, stop).
    sell_stop: tuple[datetime, int | None] | None = None
    # The local hour whose globals ``state`` holds: a send that runs past the full hour must
    # not mark the next hour as applied (20.12 review).
    hour: datetime | None = None
    # A sale of the sent AUTO program that AUTO's current plan no longer has (20.12 review).
    sale_vetoed: bool = False


class HaInverterIO:
    """Reads the live states and waits for a state to match (readback)."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._lookup = state_lookup(hass)

    def read(self, entity_id: str) -> EntitySnapshot | None:
        """Return the current snapshot of an entity."""
        return self._lookup(entity_id)

    async def async_wait_for(
        self, entity_id: str, predicate: Callable[[EntitySnapshot | None], bool]
    ) -> None:
        """Return once ``predicate`` holds (callers bound the wait with a timeout)."""
        changed = asyncio.Event()

        @callback
        def _on_change(_event: Event[EventStateChangedData]) -> None:
            changed.set()

        unsub = async_track_state_change_event(self._hass, [entity_id], _on_change)
        try:
            while not predicate(self.read(entity_id)):
                changed.clear()
                await changed.wait()
        finally:
            unsub()


class _OwnWriteSink:
    """Mark a write as VoltEMS's own before it is sent.

    Its state change arrives during the blocking service call, so marking afterwards would log
    it as an external change.
    """

    def __init__(self, sink: WriteSink, before: Callable[[str], None]) -> None:
        self._sink = sink
        self._before = before

    async def async_write(self, request: WriteRequest) -> None:
        """Mark, then delegate."""
        self._before(request.entity_id)
        await self._sink.async_write(request)


class ControlService:
    """Owns the guard and the writers of one entry."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self.lock = _shared_lock(hass, entry.entry_id)
        # Kept once the entry runs: a transaction finishing after an unload still reads its
        # own entry's state instead of failing half-way (20.12 review).
        self._runtime: VoltemsRuntimeData | None = None
        self._closed = False  # unloading: nothing new starts
        self._mapping_changed = False
        self.io = HaInverterIO(hass)
        self.tou_policy = RepairPolicy()
        self.runtime_policy = RepairPolicy()
        self.last_result: dict[str, Any] | None = None
        self._applied_hour: datetime | None = None
        self._limit_day: date | None = None
        self._confirmed: dict[str, str] = {}  # manual checklist item -> local ISO date
        self._probe_timer: CALLBACK_TYPE | None = None
        self._pending_probe: dict[str, Any] | None = None
        self._pending_until: datetime | None = None
        # D-108: automatic writes (hourly globals, repairs) start only after the first
        # successful send since control was switched on.
        self._armed = False
        # D-144: the grid state last logged by the 60 s check (a change is logged once).
        self._grid_logged = GridState.ON
        self._grid_unknown_since: datetime | None = None
        self._unsub: CALLBACK_TYPE | None = None
        self._unsub_hour: CALLBACK_TYPE | None = None
        self._tick_lock = asyncio.Lock()
        # D-139: AUTO's own sends (in memory: after a restart the first due one goes at once).
        self._auto_last_send: datetime | None = None
        self._auto_failures = 0
        self._auto_reported: AutoSend | None = None
        self._auto_decision: AutoSend | None = None  # the last check's, for the panel
        self.last_sent_at: datetime | None = None
        self._sale_logged: tuple[datetime, str] | None = None  # (local hour, outcome), D-140
        # D-155: sales whose stop SOC was reached, (local hour, stop): normal work to the end
        # of that hour, so a SOC around the stop does not flip the work mode back and forth.
        self._sell_stopped: set[tuple[datetime, int | None]] = set()
        self._signature: list[list[str]] | None = None  # writable entities (async_load)
        # D-158: an experimental preset sends nothing before every write domain was test-written.
        self._experimental = False
        self._verified: Verification | None = None
        self.guard = Guard(
            sink=_OwnWriteSink(production_sink(hass), self._mark_own),
            lookup=self.io.read,
            allowed=self._mapped,
            control_enabled=lambda: self.enabled,
            lock=self.lock,
            now=dt_util.now,
            on_event=self._on_guard_event,
            grid=self.grid_state,
        )
        self.probe = ProbeRunner(guard=self.guard, lock=self.lock, io=self.io)

    @property
    def runtime(self) -> VoltemsRuntimeData:
        """Runtime objects of the entry."""
        if self._runtime is not None:
            return self._runtime
        runtime: VoltemsRuntimeData = self.entry.runtime_data
        return runtime

    @property
    def enabled(self) -> bool:
        """Control is on (never while writes are locked)."""
        return WRITES_UNLOCKED and self.runtime.controls.control_enabled

    # ── persistence and lifecycle ──────────────────────────────────────

    async def async_load(self, mapping: InverterMapping) -> bool:
        """Return whether control was on before the restart (restored only when unlocked).

        ``mapping``: an experimental preset gates the sends (D-158); other writable entities
        than at the last save keep control off (20.12 review: the options flow, an import or
        a restore could swap them under a running control).
        """
        try:
            preset = await self.hass.async_add_executor_job(load_preset, mapping.preset_id)
        except PresetError:
            self._experimental = True  # unknown preset: never trusted (fail-closed)
        else:
            self._experimental = preset.experimental
        raw = await self._store.async_load() or {}
        # No entry id: saved up to 1.0.8 by this entry (an update keeps control on). One left by
        # a removed entry never gets here, the wizard deletes it (D-170).
        owner = raw.get("entry_id")
        if owner is not None and owner != self.entry.entry_id:
            # Left by a removed entry (D-160): a new entry starts with control off. Only the
            # day's write count stays, it limits the inverter, not the entry; the verification
            # of an experimental preset belonged to that entry's mapping.
            _LOGGER.info("Control state of a removed entry ignored; control stays off")
            raw = {"writes": raw.get("writes")}
        verified = raw.get("verified")
        if isinstance(verified, dict):
            try:
                self._verified = Verification.from_dict(verified)
            except KeyError, TypeError, ValueError:
                self._verified = None
        confirmed = raw.get("confirmed")
        if isinstance(confirmed, dict):
            known = {i.value for i in MANUAL_ITEMS}
            self._confirmed = {
                str(k): str(v) for k, v in confirmed.items() if k in known and isinstance(v, str)
            }
        pending = raw.get("probe")
        # A restart during a hold: the test value may still be in the inverter. The 60 s check
        # restores it while the entity shows the test value, or reports it (D-160).
        self._pending_probe = pending if isinstance(pending, dict) else None
        self._pending_until = dt_util.utcnow() + PENDING_PROBE_WAIT
        self._armed = bool(raw.get("armed"))
        self._load_episodes(raw)
        writes = raw.get("writes")
        if isinstance(writes, dict):
            # D-155: the daily write limit survives a restart.
            try:
                day = date.fromisoformat(str(writes["day"]))
                count = int(writes["count"])
            except KeyError, TypeError, ValueError:
                pass
            else:
                self.guard.restore_counter(day, count)
        self._signature = mapping_signature(mapping)
        stored = raw.get("mapping")
        # Stores from before 20.12 have no signature: taken as unchanged.
        self._mapping_changed = stored is not None and stored != self._signature
        if self._mapping_changed:
            _LOGGER.warning("The inverter mapping changed; control stays off until switched on")
            self._armed = False
            return False
        return bool(raw.get("enabled")) and WRITES_UNLOCKED

    def _load_episodes(self, raw: dict[str, Any]) -> None:
        """Pauses, latches and AUTO's send pacing: a reload must not reset them (20.12 review).

        Each saved setting reloads the entry; in memory only, a reload lifted the pause of a
        fight with another controller (D-059), forgot a reached sale stop (D-155) and let AUTO
        send again at once (D-139).
        """
        self.tou_policy = RepairPolicy.from_dict(raw.get("tou_policy"))
        self.runtime_policy = RepairPolicy.from_dict(raw.get("runtime_policy"))
        stopped: set[tuple[datetime, int | None]] = set()
        for item in raw.get("sell_stopped") or []:
            try:
                hour, stop = item
                key = (datetime.fromisoformat(str(hour)), None if stop is None else int(stop))
            except TypeError, ValueError:
                continue
            stopped.add(key)
        self._sell_stopped = stopped
        auto = raw.get("auto")
        if isinstance(auto, dict):
            try:
                last = auto.get("last_send")
                self._auto_last_send = datetime.fromisoformat(str(last)) if last else None
                self._auto_failures = int(auto.get("failures") or 0)
                reported = auto.get("reported")
                self._auto_reported = AutoSend(reported) if reported else None
            except TypeError, ValueError:
                self._auto_last_send, self._auto_failures, self._auto_reported = None, 0, None

    def _data(self) -> dict[str, Any]:
        held = self.probe.holding
        day, count = self.guard.counter
        return {
            "entry_id": self.entry.entry_id,
            "enabled": self.runtime.controls.control_enabled,
            "confirmed": self._confirmed,
            "armed": self._armed,
            # A restore still pending after a restart stays stored until it is done.
            "probe": held.to_dict() if held is not None else self._pending_probe,
            "writes": {"day": day.isoformat(), "count": count},
            "verified": self._verified.to_dict() if self._verified is not None else None,
            "mapping": self._signature,
            "tou_policy": self.tou_policy.to_dict(),
            "runtime_policy": self.runtime_policy.to_dict(),
            "sell_stopped": [[hour.isoformat(), stop] for hour, stop in self._sell_stopped],
            "auto": {
                "last_send": (
                    self._auto_last_send.isoformat() if self._auto_last_send is not None else None
                ),
                "failures": self._auto_failures,
                "reported": self._auto_reported.value if self._auto_reported else None,
            },
        }

    async def _async_save(self) -> None:
        await self._store.async_save(self._data())

    def _save_soon(self) -> None:
        self.hass.async_create_task(self._async_save(), "voltems_control_save")

    @callback
    def async_start(self) -> CALLBACK_TYPE:
        """Run the 60 s check (repairs and hourly globals happen only with control on).

        The 60 s interval runs from whenever HA started, so a new hour's globals would land up to
        a minute late; an extra check one second past every full hour applies them on time.
        Called once the entry's runtime data is set.
        """
        self._runtime = self.entry.runtime_data
        if self._mapping_changed:
            self._mapping_changed = False
            self.runtime.audit.async_add(
                AuditEvent(
                    dt_util.utcnow(),
                    EventType.CONTROL_CHANGE,
                    Severity.WARNING,
                    "control_off_mapping_changed",
                    {},
                )
            )
            self._save_soon()  # the new signature, control off
        self._unsub = async_track_time_interval(
            self.hass, self._tick, TICK, name="voltems_control", cancel_on_shutdown=True
        )
        self._unsub_hour = async_track_time_change(
            self.hass, self._tick, minute=0, second=HOUR_TICK_SECOND
        )
        return self._stop

    @callback
    def _stop(self) -> None:
        if self._unsub is not None:
            self._unsub()
            self._unsub = None
        if self._unsub_hour is not None:
            self._unsub_hour()
            self._unsub_hour = None
        self._cancel_probe_timer()

    # ── target and preview ─────────────────────────────────────────────

    def _context(self) -> ScheduleContext:
        return ScheduleContext(self.hass, self.entry, self.runtime)

    def target(self, kind: TargetKind) -> Target:
        """Compile what a send (or the safe profile) aims at, for now."""
        ctx = self._context()
        if kind is TargetKind.SAFE:
            normal = ctx.profiles.normal
            reserve = max(ctx.runtime.battery.reserve_soc, ctx.limits.soc_min)
            safe = replace(normal, tou_soc=max(normal.tou_soc, reserve), grid_charge=False)
            schedule: DaySchedule | None = flat_schedule(replace(ctx.profiles, normal=safe))
            source = "safe"
        elif kind is TargetKind.ACTIVE:
            # What was sent, in AUTO too: the hourly globals never run ahead of the ToU program
            # while AUTO's newest schedule waits for its send (D-139).
            applied = self.runtime.schedule.applied
            schedule = applied.hours if applied is not None else None
            # Stored with the send (D-155): AUTO's sent schedule stays AUTO's while a newer
            # plan waits, so it never gets the Manual sale margin on top.
            source = applied.source if applied is not None else "manual"
        elif self.runtime.controls.mode == "auto":
            schedule, source = self.runtime.auto.schedule, "auto"
        else:
            schedule = self.runtime.schedule.draft or ctx.initial_draft()
            source = "manual"
        if schedule is None:
            return Target(source, None, None, None)
        result, installation = ctx.compile(schedule)
        state: RuntimeState | None = None
        sell_stop: tuple[datetime, int | None] | None = None
        hour_start: datetime | None = None
        if installation is not None:
            today = ctx.prices_today()
            sell_prices = [s for _, s in today]
            # This very hour's row: in the repeated hour of the autumn change, the daily list
            # holds the first one's price (17.12 review).
            row = self.runtime.prices.at(dt_util.utcnow())
            if row is not None:
                sell_prices[dt_util.now().hour] = row.sell_final_pln_kwh
            # A Manual Sell hour needs the sale margin too; AUTO's plan already weighed it.
            floors = (
                ctx.sell_floors(ctx.floor_hours(schedule, next_occurrence=False), cyclic=True)
                if source == "manual"
                else None
            )
            states = compile_runtime(
                schedule,
                installation=installation,
                sell_prices=sell_prices,
                sell_floors=floors,
            )
            reading = self.runtime.coordinator.data.read.state
            soc = reading.battery_soc if reading is not None else None
            now = dt_util.now()
            # UTC: the repeated local hour of the autumn change is another hour (17.12 review).
            hour_start = dt_util.as_utc(now.replace(minute=0, second=0, microsecond=0))
            hour = with_day_constants(states[now.hour], states)
            vetoed = (
                source == "auto"
                and hour.work_mode is WorkMode.SELLING_FIRST
                and not self._auto_sells(now)
            )
            if vetoed:
                hour = replace(hour, work_mode=installation.normal_variant, sell_blocked=True)
            state = effective_state(hour, soc, installation.normal_variant)
            if hour.work_mode is WorkMode.SELLING_FIRST:
                key = (hour_start, hour.sell_stop_soc)
                if key in self._sell_stopped:
                    state = replace(hour, work_mode=installation.normal_variant)
                if soc is not None and state.work_mode is not WorkMode.SELLING_FIRST:
                    sell_stop = key
            return Target(
                source, schedule, result.program, state, sell_stop, hour_start, sale_vetoed=vetoed
            )
        return Target(source, schedule, result.program, state, sell_stop, hour_start)

    def _auto_sells(self, now: datetime) -> bool:
        """Whether AUTO's current plan sells in this hour too (20.12 review).

        The sent program is a daily template: a sale planned for today replays tomorrow unless
        a newer plan is sent first, and the DP may not want it then (17.12 review: 1.98 kWh of
        grid energy sold on day 2). Selling first is set by VoltEMS hour by hour, so a sale
        also needs a current adopted plan (D-155: a recent successful run) that sells now.
        """
        auto = self.runtime.auto
        if auto.schedule is None or not auto.sendable(dt_util.utcnow()):
            return False
        return auto.schedule.hours[now.hour].mode is Mode.SELL

    def _entities(self) -> ToUEntities | None:
        return ToUEntities.from_mapping(self.runtime.coordinator.mapping)

    # ── checklist (D-105) ──────────────────────────────────────────────

    def _confirmed_today(self) -> frozenset[Item]:
        today = dt_util.now().date().isoformat()
        return frozenset(Item(k) for k, day in self._confirmed.items() if day == today)

    async def async_confirm(self, item: Item, *, confirmed: bool) -> None:
        """Confirm (or withdraw) a manual checklist item for the rest of the local day."""
        if item not in MANUAL_ITEMS:
            msg = f"not a manual item: {item}"
            raise ValueError(msg)
        if confirmed:
            self._confirmed[item.value] = dt_util.now().date().isoformat()
        else:
            self._confirmed.pop(item.value, None)
        await self._async_save()

    def _snapshot_at(self) -> datetime | None:
        complete = (s for s in self.runtime.snapshots.snapshots if s.complete)
        newest = next(complete, None)
        return newest.created if newest is not None else None

    def checklist_inputs(self, *, preview_writes: int | None = None) -> ChecklistInputs:
        """Read everything the checklist looks at, now."""
        monitor = self.runtime.tou
        recent = self.runtime.audit.events([EventType.TOU_CHANGE], 1)
        return ChecklistInputs(
            now=dt_util.utcnow(),
            unlocked=WRITES_UNLOCKED,
            data_ok=self.runtime.coordinator.data.status.value == "ok",
            tou_readable=monitor.program is not None,
            change_in_progress=monitor.open_episode is not None,
            last_change=recent[0].ts if recent else None,
            quiet=QUIET,
            snapshot_at=self._snapshot_at(),
            confirmed=self._confirmed_today(),
            preview_writes=preview_writes,
        )

    def checklist(self) -> list[CheckItem]:
        """Build the checklist, with the write count of the current preview (information)."""
        preview = self.preview(TargetKind.SEND)
        writes = len(preview["tou"]["calls"]) + len(preview["runtime"]["calls"])
        return build_checklist(self.checklist_inputs(preview_writes=writes))

    def enable_blockers(self) -> list[Blocker]:
        """Why control cannot be switched on now: exactly the unmet checklist items."""
        return blockers_of(build_checklist(self.checklist_inputs()))

    def grid_state(self) -> GridState:
        """Grid connection now (D-144): off-grid or unknown stops every write."""
        return grid_state(self.runtime.coordinator.mapping, self.io.read)

    def _grid_blocker(self) -> Blocker | None:
        grid = self.grid_state()
        if grid is GridState.OFF:
            return Blocker.OFF_GRID
        if grid is GridState.UNKNOWN:
            return Blocker.GRID_UNKNOWN
        return None

    def blockers(self, kind: TargetKind, target: Target | None = None) -> list[Blocker]:
        """Every reason why ``kind`` cannot be sent now (empty = it can)."""
        target = target or self.target(kind)
        found: list[Blocker] = []
        if not WRITES_UNLOCKED:
            found.append(Blocker.WRITES_LOCKED)
        if not self.enabled or self._closed:
            found.append(Blocker.CONTROL_OFF)
        if (grid := self._grid_blocker()) is not None:
            found.append(grid)
        if self.runtime.coordinator.data.status.value != "ok":
            found.append(Blocker.DATA_NOT_OK)
        if self._entities() is None:
            found.append(Blocker.TOU_NOT_MAPPED)
        elif self.runtime.tou.program is None:
            found.append(Blocker.READBACK_INCOMPLETE)
        if target.program is None or target.state is None:
            found.append(Blocker.SCHEDULE_INVALID)
        if self.probe.holding is not None:
            found.append(Blocker.PROBE_ACTIVE)
        if self.unverified_domains():
            found.append(Blocker.PRESET_NOT_VERIFIED)
        return found

    def unverified_domains(self) -> list[str]:
        """Write domains of an experimental preset still waiting for a test write (D-158)."""
        mapping = self.runtime.coordinator.mapping
        return missing(self._verified, mapping, experimental=self._experimental)

    def preview(self, kind: TargetKind) -> dict[str, Any]:
        """Exactly what a send would write now, in order, and what blocks it (read only)."""
        target = self.target(kind)
        result: dict[str, Any] = {
            "kind": kind.value,
            "source": target.source,
            "unlocked": WRITES_UNLOCKED,
            "enabled": self.enabled,
            "armed": self.armed,
            "blocked": [b.value for b in self.blockers(kind, target)],
            "tou": {"error": None, "calls": []},
            "runtime": {"hour": dt_util.now().hour, "error": None, "calls": []},
        }
        entities = self._entities()
        physical = self.runtime.tou.program
        tou_count = 0
        if entities is None:
            result["tou"]["error"] = Blocker.TOU_NOT_MAPPED.value
        elif physical is None:
            result["tou"]["error"] = Blocker.READBACK_INCOMPLETE.value
        elif target.program is None:
            result["tou"]["error"] = Blocker.SCHEDULE_INVALID.value
        else:
            try:
                calls = tou_calls(plan_field_writes(physical, target.program, entities))
            except WriteOrderError:
                result["tou"]["error"] = "write_order"
            else:
                result["tou"]["calls"] = [c.to_dict() for c in calls]
                tou_count = len(calls)
        if target.state is None:
            result["runtime"]["error"] = Blocker.SCHEDULE_INVALID.value
        else:
            try:
                writes = plan_runtime_writes(
                    target.state, self.runtime.tou.values, self.runtime.coordinator.mapping.fields
                )
            except RuntimePlanError as err:
                result["runtime"]["error"] = str(err)
            else:
                calls = runtime_calls(writes, start=tou_count + 1)
                result["runtime"]["calls"] = [c.to_dict() for c in calls]
        return result

    # ── actions ────────────────────────────────────────────────────────

    def _writers(self, entities: ToUEntities) -> tuple[ToUWriter, RuntimeApplier]:
        writer = ToUWriter(guard=self.guard, lock=self.lock, io=self.io, entities=entities)
        applier = RuntimeApplier(
            guard=self.guard,
            lock=self.lock,
            io=self.io,
            fields=self.runtime.coordinator.mapping.fields,
        )
        return writer, applier

    async def async_send(
        self, kind: TargetKind = TargetKind.SEND, *, automatic: bool = False
    ) -> dict[str, Any]:
        """Write the target program, then the current hour's globals; refused when blocked.

        ``automatic``: AUTO's own send (D-139), logged as ``auto_tou`` so that a refusal is
        notified like the other writes nobody watches.
        """
        target = self.target(kind)
        blocked = self.blockers(kind, target)
        if blocked:
            return {"status": "blocked", "blocked": [b.value for b in blocked], "ok": False}
        entities = self._entities()
        assert entities is not None
        assert target.program is not None
        assert target.state is not None
        writer, applier = self._writers(entities)
        tou = await writer.async_write(target.program)
        self._audit_tou("auto_tou" if automatic else "tou", tou)
        result: dict[str, Any] = {
            "status": tou.status.value,
            "tou": tou.status.value,
            "tou_written": len(tou.written),
            "tou_reason": tou.reason,
        }
        if tou.status in (TxnStatus.COMMITTED, TxnStatus.NOTHING_TO_DO):
            await self._mark_applied(target)
            if kind is TargetKind.SEND and not self._armed:
                self._armed = True  # D-108: automatic writes may start now
                await self._async_save()
            run = await applier.async_apply(target.state, self.runtime.tou.values)
            self._audit_txn("runtime", run.status.value, run.reason, len(run.written))
            self._audit_sale(target.state, vetoed=target.sale_vetoed)
            self._latch_sell_stop(target)
            result["runtime"] = run.status.value
            result["runtime_written"] = len(run.written)
            result["runtime_reason"] = run.reason
            # The hour whose globals were written, not the clock after the writes.
            self._applied_hour = target.hour
        result["ok"] = send_ok(result)
        self.last_result = result
        self.last_sent_at = dt_util.utcnow()
        return result

    def _latch_sell_stop(self, target: Target) -> None:
        """Keep normal work to the end of the hour once a sale reached its stop (D-155)."""
        if target.sell_stop is None:
            return
        hour = target.sell_stop[0]
        self._sell_stopped = {k for k in self._sell_stopped if k[0] == hour}
        self._sell_stopped.add(target.sell_stop)
        self._save_soon()

    async def _mark_applied(self, target: Target) -> None:
        if target.schedule is None or target.program is None or target.source == "safe":
            return
        current = self.runtime.schedule.applied
        # The hours matter too: a change of globals only (e.g. the grid charge current) keeps
        # the program, but the hourly check follows the sent hours (D-114).
        if (
            current is not None
            and current.program == target.program
            and current.hours == target.schedule
            and current.source == target.source
        ):
            return
        await self.runtime.schedule.async_set_applied(
            AppliedSchedule(target.schedule, target.program, dt_util.utcnow(), target.source)
        )

    def restore_blockers(self) -> list[Blocker]:
        """Why control cannot come back on after a restart.

        Only the safety conditions: the checklist is for taking over (D-105) and its manual
        confirmations expire daily. Data and readback are checked by every write (fail-closed)
        and are often missing for minutes after a restart.
        """
        found: list[Blocker] = []
        if not WRITES_UNLOCKED:
            found.append(Blocker.WRITES_LOCKED)
        return found

    @property
    def armed(self) -> bool:
        """Automatic writes may run (after the first send since switching on, D-108)."""
        return self.enabled and self._armed

    async def async_enable(self, *, restore: bool = False) -> list[Blocker]:
        """Switch control on; returns the blockers when refused.

        Switching on writes nothing: hourly globals and repairs wait for the first send
        (D-108). A restore after a restart keeps whether that send already happened.
        """
        blocked = self.restore_blockers() if restore else self.enable_blockers()
        if blocked:
            return blocked
        if not restore:
            # Switching on by the user lifts the pauses (D-097); a restore keeps them.
            self._armed = False
            self.tou_policy.resume()
            self.runtime_policy.resume()
        self.runtime.controls.control_enabled = True
        await self._async_save()
        self._audit_control(True, safe=False, restored=restore)
        return []

    async def async_disable(self, *, safe_profile: bool) -> dict[str, Any] | None:
        """Switch control off; optionally load the safe profile first (D-060, D-094).

        Always switches off: it is the kill switch. A running check or transaction finishes
        first (at most ``DISABLE_WAIT``), so its remaining writes and its rollback are not
        refused half-way; the checks stay out until control is off. The log says whether the
        safe profile really went in (20.12 review: it said so even when the send was refused).
        """
        result = None
        if self.probe.holding is not None:
            await self.async_probe_release()
        ticks = await self._hold_ticks(DISABLE_WAIT)
        try:
            if not await self.lock.async_wait_idle(DISABLE_WAIT):
                _LOGGER.warning("Switching control off while a transaction still runs")
            if self.enabled and safe_profile:
                result = await self.async_send(TargetKind.SAFE)
            self.runtime.controls.control_enabled = False
            self._armed = False
        finally:
            if ticks:
                self._tick_lock.release()
        await self._async_save()
        self._audit_control(False, safe=safe_profile, result=result)
        return result

    async def _hold_ticks(self, wait_s: float) -> bool:
        """Keep the 60 s and hourly checks out; False when one still runs after ``wait_s``."""
        try:
            async with asyncio.timeout(wait_s):
                await self._tick_lock.acquire()
        except TimeoutError:
            return False
        return True

    # ── what the inverter runs now (docs/12, pt 1) ─────────────────────

    def execution_view(self) -> dict[str, Any]:
        """Describe what VoltEMS can tell about the inverter now (the panel's "Now" row).

        Cheap (read on every panel update): no compilation. ``state``: ``off`` (control off,
        AUTO only proposes), ``not_armed`` (on, before the first send, D-108), ``held``
        (nothing automatic now: ``held`` lists why) or ``active``. ``auto_pending``: AUTO's
        adopted schedule differs from the sent one; ``auto_decision`` says why it waits.
        """
        runtime = self.runtime
        applied = runtime.schedule.applied
        held: list[str] = []
        grid = self.grid_state()
        if grid is GridState.OFF:
            held.append(Blocker.OFF_GRID.value)
        elif grid is GridState.UNKNOWN:
            held.append(Blocker.GRID_UNKNOWN.value)
        if runtime.coordinator.data.status.value != "ok":
            held.append(Blocker.DATA_NOT_OK.value)
        if self.tou_policy.paused or self.runtime_policy.paused:
            held.append("repair_paused")
        if self.probe.holding is not None:
            held.append(Blocker.PROBE_ACTIVE.value)
        if runtime.controls.mode == "auto" and self._auto_decision in (
            AutoSend.PAUSED,
            AutoSend.BUDGET,
        ):
            held.append(f"auto_{self._auto_decision.value}")
        if not self.enabled:
            state = "off"
        elif not self._armed:
            state = "not_armed"
        else:
            state = "held" if held else "active"
        pending = False
        if runtime.controls.mode == "auto" and runtime.auto.schedule is not None:
            sent = applied.hours if applied is not None else None
            pending = bool(differing_hours(runtime.auto.schedule, sent))
        reading = runtime.coordinator.data.read.state
        work_mode = runtime.tou.values.get("work_mode")
        return {
            "state": state,
            "held": held,
            "tou": runtime.tou.report.status.value,
            "work_mode": work_mode if isinstance(work_mode, str) else None,
            "read_at": reading.read_at.isoformat() if reading is not None else None,
            "applied_source": applied.source if applied is not None else None,
            "applied_at": applied.at.isoformat() if applied is not None else None,
            "last_send_ok": send_ok(self.last_result) if self.last_result else None,
            "last_send_at": self.last_sent_at.isoformat() if self.last_sent_at else None,
            "auto_pending": pending,
            "auto_decision": self._auto_decision.value if self._auto_decision else None,
        }

    # ── test write of one field (D-106) ────────────────────────────────

    def _probe_fields(self) -> dict[str, Any]:
        observed = {
            name: entity_id
            for entity_id, name in writable_entities(self.runtime.coordinator.mapping).items()
        }
        return {f.field: f for f in probe_fields(observed, self.io.read)}

    def probe_blockers(self) -> list[Blocker]:
        """Why a test write cannot run now (control must be on: never while locked)."""
        found: list[Blocker] = []
        if not WRITES_UNLOCKED:
            found.append(Blocker.WRITES_LOCKED)
        if not self.enabled:
            found.append(Blocker.CONTROL_OFF)
        if (grid := self._grid_blocker()) is not None:
            found.append(grid)
        if self.runtime.coordinator.data.status.value != "ok":
            found.append(Blocker.DATA_NOT_OK)
        if self.probe.holding is not None:
            found.append(Blocker.PROBE_ACTIVE)
        return found

    def _plan_probe(self, field: str, value: object, hold_min: int) -> ProbePlan:
        ctx = self._context()
        reserve = max(ctx.runtime.battery.reserve_soc, ctx.limits.soc_min)
        return plan_probe(self._probe_fields(), field, value, hold_min, reserve_soc=reserve)

    def probe_preview(
        self, field: str | None = None, value: object = None, hold_min: int = 0
    ) -> dict[str, Any]:
        """List the fields that can be test-written and, for a choice, the exact two calls."""
        held = self.probe.holding
        result: dict[str, Any] = {
            "fields": [f.to_dict() for f in self._probe_fields().values()],
            "holds": list(HOLD_CHOICES),
            "blocked": [b.value for b in self.probe_blockers()],
            "holding": held.to_dict() if held is not None else None,
            "plan": None,
            "calls": [],
            "error": None,
            "verification": {
                "experimental": self._experimental,
                "missing": self.unverified_domains(),
            },
        }
        if field is None:
            return result
        try:
            plan = self._plan_probe(field, value, hold_min)
        except ProbePlanError as err:
            result["error"] = err.code.value
        else:
            result["plan"] = plan.to_dict()
            result["calls"] = plan.calls()
        return result

    async def async_probe(self, field: str, value: object, hold_min: int) -> dict[str, Any]:
        """Run a test write (refused with the reasons while blocked)."""
        blocked = self.probe_blockers()
        if blocked:
            return {"status": "blocked", "blocked": [b.value for b in blocked]}
        try:
            plan = self._plan_probe(field, value, hold_min)
        except ProbePlanError as err:
            return {"status": "error", "error": err.code.value}
        result = await self.probe.async_run(plan)
        await self._after_probe(result)
        if result.status is ProbeStatus.HOLDING:
            restore_at = dt_util.utcnow() + timedelta(minutes=plan.hold_min)
            self._probe_timer = async_call_later(
                self.hass, timedelta(minutes=plan.hold_min), self._probe_timeout
            )
            return {**result.to_dict(), "restore_at": restore_at.isoformat()}
        return result.to_dict()

    async def async_probe_release(self) -> dict[str, Any] | None:
        """Restore a held test write now."""
        self._cancel_probe_timer()
        result = await self.probe.async_release()
        if result is None:
            return None
        await self._after_probe(result)
        return result.to_dict()

    @callback
    def _probe_timeout(self, _now: datetime) -> None:
        self._probe_timer = None
        self.hass.async_create_task(self.async_probe_release(), "voltems_probe_restore")

    def _cancel_probe_timer(self) -> None:
        if self._probe_timer is not None:
            self._probe_timer()
            self._probe_timer = None

    async def _after_probe(self, result: ProbeResult) -> None:
        """Log the outcome; a failed restore pauses repairs and is notified (D-106).

        A restored test write confirms its domain for an experimental preset (D-158).
        """
        if result.status is ProbeStatus.RESTORED:
            mapping = self.runtime.coordinator.mapping
            self._verified = record(self._verified, mapping, result.plan.entity_id)
        failed = result.status is ProbeStatus.FAILED
        if failed:
            self.tou_policy.pause()
            self.runtime_policy.pause()
        self.runtime.audit.async_add(
            AuditEvent(
                dt_util.utcnow(),
                EventType.ERROR if failed else EventType.TXN,
                Severity.ERROR if failed else Severity.INFO,
                f"probe_{result.status.value}",
                {**_probe_params(result.plan.to_dict()), "reason": result.reason or ""},
            )
        )
        await self._async_save()

    # ── 60 s check (control on only) ───────────────────────────────────

    async def async_unload(self) -> None:
        """Before the entry unloads (every saved setting reloads).

        Nothing new starts, a held test write goes back, a running check or transaction may
        finish (at most ``UNLOAD_WAIT``) and the state is saved. Before 20.12 a reload in the
        middle of a transaction failed its next write without a rollback, or let it run on
        beside the new service's writes.
        """
        self._closed = True
        self._stop()
        if self.probe.holding is not None:
            await self.async_probe_release()
        ticks = await self._hold_ticks(UNLOAD_WAIT)
        try:
            if not await self.lock.async_wait_idle(UNLOAD_WAIT):
                _LOGGER.warning("A transaction still runs while VoltEMS unloads")
        finally:
            if ticks:
                self._tick_lock.release()
        await self._async_save()

    async def _restore_pending_probe(self, now: datetime) -> None:
        """Finish a test write held over a restart (D-160, replaces "report only" of D-106).

        The previous value is written back only while the entity still shows the test value:
        it may have been restored already, or changed since by the user. Unreadable: wait for
        the entity up to PENDING_PROBE_WAIT, then report. Only with control on: the guard
        writes nothing otherwise (a hold needs control on, and control comes back on before the
        first check, so this is reported only when it did not).
        """
        pending = self._pending_probe
        if pending is None:
            return
        try:
            plan = ProbePlan.from_dict(pending)
        except KeyError, TypeError, ValueError, ProbePlanError:
            await self._report_pending_probe(pending, "invalid")
            return
        snapshot = self.io.read(plan.entity_id)
        if snapshot is None or snapshot.state in UNAVAILABLE_STATES:
            if self._pending_until is None or now >= self._pending_until:
                await self._report_pending_probe(pending, "unreadable")
            return
        if confirms(plan.before)(snapshot):
            self._pending_probe = None  # already back: nothing to do
            await self._async_save()
            return
        if not confirms(plan.after)(snapshot):
            await self._report_pending_probe(pending, "changed")
            return
        if not self.enabled:
            await self._report_pending_probe(pending, "control_off")
            return
        result = await self.probe.async_restore(plan)
        if result is None:
            return  # another transaction runs: the next check tries again
        self._pending_probe = None
        await self._after_probe(result)

    async def _report_pending_probe(self, pending: dict[str, Any], reason: str) -> None:
        self._pending_probe = None
        self.runtime.audit.async_add(
            AuditEvent(
                dt_util.utcnow(),
                EventType.ERROR,
                Severity.ERROR,
                "probe_not_restored",
                {**_probe_params(pending), "reason": reason},
            )
        )
        await self._async_save()

    async def _tick(self, now: datetime) -> None:
        # The hourly and the 60 s check may coincide: one at a time, the other is skipped.
        if self._closed or self._tick_lock.locked():
            return
        async with self._tick_lock:
            await self._run_tick(now)

    async def _run_tick(self, now: datetime) -> None:
        await self._restore_pending_probe(now)
        if not self.enabled or self.lock.active is not None:
            return
        if self._held():
            return
        if not self._armed:
            return  # D-108: nothing automatic before the first send
        await self._auto_send(now)
        entities = self._entities()
        target = self.target(TargetKind.ACTIVE)
        if entities is None or target.program is None or target.state is None:
            return
        writer, applier = self._writers(entities)
        decision = self.tou_policy.decide(now, self.runtime.tou.report.status, control_on=True)
        if decision is RepairDecision.REPAIR:
            expected = self.runtime.schedule.expected_program
            if expected is not None:
                tou = await writer.async_write(expected)
                self._audit_tou("tou_repair", tou)
                self._record(self.tou_policy, now, tou.status.value)
        hour = dt_util.as_utc(dt_util.as_local(now).replace(minute=0, second=0, microsecond=0))
        scheduled = hour != self._applied_hour  # a new hour: its globals are due, not a repair
        # The sale reached its stop: an expected change of the work mode, not a repair (D-155).
        stop = target.sell_stop is not None and target.sell_stop not in self._sell_stopped
        if not scheduled and not stop:
            try:
                drift = bool(
                    plan_runtime_writes(
                        target.state,
                        self.runtime.tou.values,
                        self.runtime.coordinator.mapping.fields,
                    )
                )
            except RuntimePlanError:
                return  # unreadable: never act (fail-closed)
            if not drift:
                return
            decision = self.runtime_policy.decide(now, SyncStatus.OUT_OF_SYNC, control_on=True)
            if decision is not RepairDecision.REPAIR:
                return
        run = await applier.async_apply(target.state, self.runtime.tou.values)
        self._audit_txn("runtime", run.status.value, run.reason, len(run.written))
        self._latch_sell_stop(target)
        if scheduled:
            self._audit_sale(target.state, vetoed=target.sale_vetoed)
            self._applied_hour = hour
        elif not stop:
            self._record(self.runtime_policy, now, run.status.value)

    async def _auto_send(self, now: datetime) -> None:
        """Send AUTO's adopted schedule when its difference matters (D-139)."""
        auto = self.runtime.auto.schedule
        if self.runtime.controls.mode != "auto":
            self._auto_failures, self._auto_reported = 0, None  # a fresh start in AUTO
            return
        if auto is None or not self.runtime.auto.sendable(now):
            return  # D-155: only a plan made by a successful run that is still current
        applied = self.runtime.schedule.applied
        sent = applied.hours if applied is not None else None
        local = dt_util.as_local(now)
        decision = decide_auto_send(
            auto=auto,
            sent=sent,
            now=local,
            last_send=self._auto_last_send,
            writes_today=self.guard.sent_today,
            failures=self._auto_failures,
        )
        self._auto_decision = decision
        if decision in (AutoSend.PAUSED, AutoSend.BUDGET):
            if self._auto_reported is not decision:  # once per episode
                self._auto_reported = decision
                self.runtime.audit.async_add(
                    AuditEvent(
                        dt_util.utcnow(),
                        EventType.CONTROL_CHANGE,
                        Severity.WARNING,
                        f"auto_send_{decision.value}",
                        {"writes": self.guard.sent_today},
                    )
                )
            return
        if decision is not AutoSend.SEND:
            return
        hours = differing_hours(auto, sent)
        self._auto_last_send = local
        result = await self.async_send(TargetKind.SEND, automatic=True)
        ok = send_ok(result)  # D-155: the program and the hour's globals both
        self._auto_failures = 0 if ok else self._auto_failures + 1
        if ok:
            self._auto_reported = None
        self._save_soon()
        self.runtime.audit.async_add(
            AuditEvent(
                dt_util.utcnow(),
                EventType.PLAN,
                Severity.INFO if ok else Severity.WARNING,
                "auto_sent" if ok else "auto_send_failed",
                {
                    "hours": len(hours),
                    "written": int(result.get("tou_written", 0))
                    + int(result.get("runtime_written", 0)),
                    "status": _send_status(result),
                },
                details={"differing_hours": hours, "blocked": result.get("blocked", [])},
            )
        )

    def _held(self) -> bool:
        """Nothing automatic now: off-grid, unknown grid or inverter data not OK.

        D-155 fail-closed: no repair, hourly globals or AUTO send on stale or missing inverter
        data (the guard checks only the written entity itself). That episode is logged by the
        notifier (``inverter_data_stale``); the grid's here.
        """
        grid_held = self._grid_hold()
        return grid_held or self.runtime.coordinator.data.status.value != "ok"

    def _grid_hold(self) -> bool:
        """Off-grid or an unknown grid state: nothing automatic; each change logged once (D-144).

        Off-grid is logged at once; an unknown state only after ``GRID_UNKNOWN_GRACE``.
        """
        now = dt_util.utcnow()
        grid = self.grid_state()
        held = grid in (GridState.OFF, GridState.UNKNOWN)
        report = grid
        if grid is GridState.UNKNOWN:
            self._grid_unknown_since = self._grid_unknown_since or now
            if now - self._grid_unknown_since < GRID_UNKNOWN_GRACE:
                report = self._grid_logged  # not yet: nothing to log
        else:
            self._grid_unknown_since = None
        previous, self._grid_logged = self._grid_logged, report
        if report is not previous:
            if grid is GridState.OFF:
                self._audit_grid(EventType.CONTROL_CHANGE, Severity.WARNING, "control_off_grid")
            elif grid is GridState.UNKNOWN:
                self._audit_grid(EventType.ERROR, Severity.ERROR, "control_grid_unknown")
            elif previous in (GridState.OFF, GridState.UNKNOWN):
                self._audit_grid(EventType.CONTROL_CHANGE, Severity.INFO, "control_grid_back")
        return held

    def _audit_grid(self, event_type: EventType, severity: Severity, key: str) -> None:
        self.runtime.audit.async_add(AuditEvent(dt_util.utcnow(), event_type, severity, key, {}))

    def _record(self, policy: RepairPolicy, now: datetime, status: str) -> None:
        outcome = {
            TxnStatus.COMMITTED.value: RepairOutcome.DONE,
            TxnStatus.NOTHING_TO_DO.value: RepairOutcome.DONE,
            RuntimeStatus.APPLIED.value: RepairOutcome.DONE,
            TxnStatus.FAILED.value: RepairOutcome.MIXED,
        }.get(status, RepairOutcome.REFUSED)
        escalated = policy.record(now, outcome)
        self._save_soon()
        if escalated:
            self.runtime.audit.async_add(
                AuditEvent(
                    dt_util.utcnow(),
                    EventType.ERROR,
                    Severity.ERROR,
                    "control_repair_paused",
                    {"status": status},
                )
            )

    # ── audit ──────────────────────────────────────────────────────────

    def _mapped(self, entity_id: str) -> bool:
        """Only writable fields of the mapped inverter may be written (D-107, D-158)."""
        return entity_id in writable_entities(self.runtime.coordinator.mapping)

    @callback
    def _mark_own(self, entity_id: str) -> None:
        self.runtime.tou.note_own_write(entity_id, dt_util.utcnow())

    @callback
    def _on_guard_event(self, event: GuardEvent) -> None:
        sent = event.outcome == "sent"
        if sent:
            # D-155: the count survives a restart (at most the limit's 200 saves a day).
            self.hass.async_create_task(self._async_save(), "voltems_control_save")
        if event.outcome == Rejection.DAILY_LIMIT.value and self._limit_day != event.ts.date():
            # Once a day: the following refusals are in the log as plain write events.
            self._limit_day = event.ts.date()
            self.runtime.audit.async_add(
                AuditEvent(
                    dt_util.utcnow(),
                    EventType.WRITE,
                    Severity.ERROR,
                    "write_limit",
                    {"limit": event.detail},
                )
            )
        self.runtime.audit.async_add(
            AuditEvent(
                dt_util.utcnow(),
                EventType.WRITE,
                Severity.INFO if sent else Severity.WARNING,
                "inverter_write",
                {"field": event.request.field, "outcome": event.outcome},
                details={
                    "entity_id": event.request.entity_id,
                    "value": event.request.value,
                    "txn": event.txn_id,
                    "detail": event.detail,
                },
            )
        )

    def _audit_tou(self, kind: str, tou: TxnResult) -> None:
        """Log a ToU transaction, with the fields the inverter reverted (D-169)."""
        details = {"retried": [w.field for w in tou.retried]} if tou.retried else None
        self._audit_txn(kind, tou.status.value, tou.reason, len(tou.written), details)

    def _audit_txn(
        self,
        kind: str,
        status: str,
        reason: str | None,
        written: int,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Log a transaction as ``txn_<status>`` (D-101: keys shared with the notifications)."""
        ok = status in ("committed", "nothing_to_do", "applied")
        self.runtime.audit.async_add(
            AuditEvent(
                dt_util.utcnow(),
                EventType.TXN,
                Severity.INFO if ok else Severity.ERROR,
                f"txn_{status}",
                {"kind": kind, "status": status, "written": written, "reason": reason or ""},
                details or {},
            )
        )

    def _audit_sale(self, state: RuntimeState, *, vetoed: bool = False) -> None:
        """Log a Sell hour as it starts: the price against the thresholds (D-138).

        28.11 a sale started at about 0.96 PLN/kWh; the draft was replaced before anyone could
        see which thresholds let it through.
        """
        if not state.sell_blocked and state.sell_price is None:
            return  # not a Sell hour
        price, least = state.sell_price, state.sell_min_price
        if vetoed:
            outcome = "not_planned"
        elif state.sell_blocked:
            if price is None:
                outcome = "price_unknown"
            elif state.sell_floor is None and 0 < price >= (least or 0.0):
                # Manual: the floor could not be weighed (no forecast): fail closed (D-130).
                outcome = "floor_unknown"
            else:
                outcome = "blocked"
        elif state.work_mode is WorkMode.SELLING_FIRST:
            outcome = "started"
        else:
            outcome = "at_stop"  # the SOC is already at the stop (or unknown)
        hour = dt_util.as_utc(dt_util.now().replace(minute=0, second=0, microsecond=0))
        if self._sale_logged == (hour, outcome):
            return  # AUTO's sends within the hour: once, again only when the outcome changes
        self._sale_logged = (hour, outcome)
        reading = self.runtime.coordinator.data.read.state
        soc = reading.battery_soc if reading is not None else None

        def num(value: float | None) -> float | str:
            return round(value, 2) if value is not None else "—"

        self.runtime.audit.async_add(
            AuditEvent(
                dt_util.utcnow(),
                EventType.PLAN,
                Severity.INFO,
                f"sale_hour_{outcome}",
                {
                    "hour": dt_util.now().hour,
                    "price": num(state.sell_price),
                    "min": num(state.sell_min_price),
                    "floor": num(state.sell_floor),
                    "stop": state.sell_stop_soc if state.sell_stop_soc is not None else "—",
                    "soc": round(soc) if soc is not None else "—",
                },
            )
        )

    def _audit_control(
        self,
        enabled: bool,
        *,
        safe: bool,
        restored: bool = False,
        result: dict[str, Any] | None = None,
    ) -> None:
        params: dict[str, Any] = {}
        severity = Severity.WARNING
        if enabled:
            # Back on after a restart or reload: logged, not notified (D-114).
            key = "control_restored" if restored else "control_enabled"
        elif not safe or result is None:
            key = "control_disabled"  # nothing written (also: control was already off)
        elif send_ok(result):
            key = "control_disabled_safe"
        else:
            # Off anyway, but the inverter keeps its last program and settings.
            key, severity = "control_disabled_safe_failed", Severity.ERROR
            blocked = result.get("blocked") or []
            params = {"status": ", ".join(blocked) if blocked else _send_status(result)}
        self.runtime.audit.async_add(
            AuditEvent(dt_util.utcnow(), EventType.CONTROL_CHANGE, severity, key, params)
        )


def _probe_params(plan: dict[str, Any]) -> dict[str, Any]:
    """Audit parameters of a test write (white list of the plan's fields)."""

    def text(value: object) -> str:
        if isinstance(value, bool):
            return "on" if value else "off"
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        return str(value)

    return {
        "field": str(plan.get("field", "")),
        "entity_id": str(plan.get("entity_id", "")),
        "value": text(plan.get("after")),
        "before": text(plan.get("before")),
    }


def send_ok(result: dict[str, Any]) -> bool:
    """Tell whether a send succeeded: the program and the hour's globals both (D-155)."""
    tou_ok = result.get("tou") in (TxnStatus.COMMITTED.value, TxnStatus.NOTHING_TO_DO.value)
    runtime_ok = result.get("runtime") in (
        RuntimeStatus.APPLIED.value,
        RuntimeStatus.NOTHING_TO_DO.value,
    )
    return tou_ok and runtime_ok


def _send_status(result: dict[str, Any]) -> str:
    """Return the status of the stage that decided a send: the globals' after the program's."""
    if result.get("tou") in (TxnStatus.COMMITTED.value, TxnStatus.NOTHING_TO_DO.value):
        return str(result.get("runtime", ""))
    return str(result.get("status", ""))
