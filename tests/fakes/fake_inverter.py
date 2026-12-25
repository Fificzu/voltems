"""Simulator of the Sunsynk add-on's ToU entities (no hardware, no HA).

Behaves like the add-on observed on a real HA (D-059):
- ``progN_time`` options are the window between the neighbours' starts (inclusive, cyclic),
  republished after every time change, optionally with an extra delay (MQTT round trip);
- writes are applied after ``delay`` seconds;
- a time outside the current window is silently ignored (what the add-on does is unverified,
  ignoring is the harder case: only readback notices it).

Variant ``free_times`` (ha-solarman, ESPHome, D-158): start times are ``time`` entities that take
any value (``HH:MM:SS``), a slot's grid charge is a ``switch`` and each slot has a read-only
``Sell`` switch.

Fault injection: ``reject`` (the write call raises), ``apply_then_reject`` (applied, then the
call raises; once per entity), ``ignore`` (accepted, never applied),
``fail_after`` (every write after the first N raises), ``stale_windows`` (writes land but the
windows are never republished: the add-on missed HA's "online" status, D-128), ``revert``
(entity -> how many of its start-time writes show at once but fall back to the old value, with
the windows unchanged: the inverter did not keep them, D-169).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping

from custom_components.voltems.adapter.mapping import EntitySnapshot, FieldMapping
from custom_components.voltems.adapter.tou import SlotEntities, ToUEntities, read_program
from custom_components.voltems.executor.guard import WriteRequest
from custom_components.voltems.executor.write_order import window_options
from custom_components.voltems.planner.model import ToUProgram, format_hmm, parse_hmm

CHARGE_OPTIONS = {
    "none": "No Grid or Gen",
    "grid": "Allow Grid",
    "gen": "Allow Gen",
    "grid_gen": "Allow Grid & Gen",
}
SWITCH_CHARGE = {"grid": "on", "none": "off"}
CAPACITY_ATTRS = {"min": 15, "max": 100, "step": 1, "unit_of_measurement": "%"}
POWER_ATTRS = {"min": 0, "max": 12000, "step": 1, "unit_of_measurement": "W"}


WORK_MODES = {
    "selling_first": "Allow Export",
    "zero_export_load": "Essentials",
    "zero_export_ct": "Zero Export",
}
# Global controls as on a real add-on: (field, entity pattern, initial state, attributes).
AMPS = {"min": 0, "max": 240, "step": 1}
CONTROLS: tuple[tuple[str, str, str, Mapping[str, object]], ...] = (
    ("work_mode", "select.{p}_load_limit", "Zero Export", {"options": list(WORK_MODES.values())}),
    ("solar_export", "switch.{p}_solar_export", "on", {}),
    ("export_limit_power", "number.{p}_export_limit_power", "7500", POWER_ATTRS),
    ("battery_max_charge_current", "number.{p}_battery_max_charge_current", "180", AMPS),
    ("battery_max_discharge_current", "number.{p}_battery_max_discharge_current", "180", AMPS),
    ("grid_charge_enabled", "switch.{p}_grid_charge_enabled", "on", {}),
    ("grid_charge_battery_current", "number.{p}_grid_charge_battery_current", "100", AMPS),
)


def _number_state(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


class FakeInverter:
    """ToU entities of one inverter; also the guard's sink and the writer's IO."""

    def __init__(
        self,
        program: ToUProgram,
        *,
        prefix: str = "deye",
        step: int = 15,
        delay: float = 0.0,
        window_delay: float = 0.0,
        free_times: bool = False,
    ) -> None:
        self.free_times = free_times
        count = len(program.slots)
        if free_times:
            self.entities = ToUEntities(
                tuple(
                    SlotEntities(
                        f"time.{prefix}_time_of_use_{n}_start",
                        f"number.{prefix}_time_of_use_{n}_soc",
                        f"number.{prefix}_time_of_use_{n}_out_power",
                        f"switch.{prefix}_time_of_use_{n}_grid_charge",
                        f"switch.{prefix}_time_of_use_{n}_sell",
                    )
                    for n in range(1, count + 1)
                ),
                SWITCH_CHARGE,
            )
        else:
            self.entities = ToUEntities(
                tuple(
                    SlotEntities(
                        f"select.{prefix}_prog{n}_time",
                        f"number.{prefix}_prog{n}_capacity",
                        f"number.{prefix}_prog{n}_power",
                        f"select.{prefix}_prog{n}_charge",
                    )
                    for n in range(1, count + 1)
                ),
                CHARGE_OPTIONS,
            )
        self.step = step
        self.delay = delay
        self.window_delay = window_delay
        self.reject: set[str] = set()
        self.ignore: set[str] = set()
        # Applied, then the call raises anyway (e.g. a timeout after the inverter took it).
        self.apply_then_reject: set[str] = set()
        self.fail_after: int | None = None
        self.stale_windows = False
        self.revert: dict[str, int] = {}
        self.revert_delay = 0.01
        self.calls: list[WriteRequest] = []
        self.applied: list[tuple[str, str]] = []
        self._states: dict[str, EntitySnapshot] = {}
        self._event: asyncio.Event | None = None
        self._pending = 0
        self._idle = asyncio.Event()
        self._idle.set()
        times = list(program.times)
        for slot, ents in zip(program.slots, self.entities.slots, strict=True):
            self._states[ents.capacity] = EntitySnapshot(str(slot.soc), CAPACITY_ATTRS)
            self._states[ents.power] = EntitySnapshot(str(slot.power_w), POWER_ATTRS)
            if free_times:
                self._states[ents.charge] = EntitySnapshot(SWITCH_CHARGE[slot.charge.value])
                assert ents.sell is not None
                self._states[ents.sell] = EntitySnapshot("off")
            else:
                self._states[ents.charge] = EntitySnapshot(
                    CHARGE_OPTIONS[slot.charge.value], {"options": list(CHARGE_OPTIONS.values())}
                )
        self._publish_times(times)

    def add_controls(self, prefix: str = "deye") -> dict[str, FieldMapping]:
        """Add the global control entities; returns their field mapping (as the preset's)."""
        fields: dict[str, FieldMapping] = {}
        for name, pattern, state, attrs in CONTROLS:
            entity_id = pattern.format(p=prefix)
            self._states[entity_id] = EntitySnapshot(state, attrs)
            fields[name] = FieldMapping(
                entity_id, values=WORK_MODES if name == "work_mode" else None
            )
        return fields

    # ── state ──────────────────────────────────────────────────────────

    def read(self, entity_id: str) -> EntitySnapshot | None:
        """Current snapshot (``None`` = unknown to HA)."""
        return self._states.get(entity_id)

    def set_state(self, entity_id: str, state: str) -> None:
        """Force a state (e.g. ``unavailable``), keeping the attributes."""
        old = self._states[entity_id]
        self._states[entity_id] = EntitySnapshot(state, old.attributes)
        self._notify()

    def program(self) -> ToUProgram | None:
        """The program as the integration would read it."""
        return read_program(self.read, self.entities)

    def _times(self) -> list[int]:
        times = []
        for ents in self.entities.slots:
            minute = parse_hmm(self._states[ents.time].state)
            assert minute is not None
            times.append(minute)
        return times

    def _publish_times(self, times: list[int]) -> None:
        if self.free_times:
            for index, ents in enumerate(self.entities.slots):
                minute = times[index]
                self._states[ents.time] = EntitySnapshot(f"{minute // 60:02d}:{minute % 60:02d}:00")
            self._notify()
            return
        for index, ents in enumerate(self.entities.slots):
            options = [format_hmm(t) for t in window_options(times, index, self.step)]
            self._states[ents.time] = EntitySnapshot(format_hmm(times[index]), {"options": options})
        self._notify()

    def _notify(self) -> None:
        if self._event is not None:
            self._event.set()
            self._event = None

    # ── sink ───────────────────────────────────────────────────────────

    async def async_write(self, request: WriteRequest) -> None:
        """Accept a write like the add-on's service call would."""
        self.calls.append(request)
        if request.entity_id in self.reject:
            msg = f"service call failed for {request.entity_id}"
            raise RuntimeError(msg)
        if self.fail_after is not None and len(self.calls) > self.fail_after:
            msg = "injected failure"
            raise RuntimeError(msg)
        if request.entity_id in self.ignore:
            return
        if request.entity_id in self.apply_then_reject:
            self.apply_then_reject.discard(request.entity_id)  # once: the undo goes through
            self._apply(request.entity_id, request.value)
            msg = f"service call failed after applying {request.entity_id}"
            raise RuntimeError(msg)
        self._later(self.delay, lambda: self._apply(request.entity_id, request.value))

    def _apply(self, entity_id: str, value: float | str | bool) -> None:
        old = self._states[entity_id]
        if entity_id.startswith("select.") and entity_id.endswith("_time"):
            options = old.attributes.get("options", [])
            if value not in options:
                return  # outside the window: ignored by the add-on
            # The new start shows at once; the windows follow after the MQTT round trip.
            self._states[entity_id] = EntitySnapshot(str(value), old.attributes)
            self.applied.append((entity_id, str(value)))
            self._notify()
            if self.revert.get(entity_id):
                self.revert[entity_id] -= 1
                self._later(self.revert_delay, lambda: self.set_state(entity_id, old.state))
                return
            if not self.stale_windows:
                self._later(self.window_delay, lambda: self._publish_times(self._times()))
            return
        if isinstance(value, bool):
            state = "on" if value else "off"
        elif isinstance(value, int | float):
            state = _number_state(value)
        else:
            state = value
        self._states[entity_id] = EntitySnapshot(state, old.attributes)
        self.applied.append((entity_id, state))
        self._notify()

    def _later(self, delay: float, action: Callable[[], None]) -> None:
        self._pending += 1
        self._idle.clear()

        def run() -> None:
            self._pending -= 1
            action()
            if not self._pending:
                self._idle.set()

        asyncio.get_running_loop().call_later(delay, run)

    async def async_idle(self) -> None:
        """Wait until every delayed apply/republish has happened."""
        await self._idle.wait()

    # ── io ─────────────────────────────────────────────────────────────

    async def async_wait_for(
        self, entity_id: str, predicate: Callable[[EntitySnapshot | None], bool]
    ) -> None:
        """Return once ``predicate`` holds for ``entity_id`` (the caller bounds the wait)."""
        while not predicate(self.read(entity_id)):
            if self._event is None:
                self._event = asyncio.Event()
            await self._event.wait()
