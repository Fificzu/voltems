"""Inverter control on a fake HA (D-098): preview while locked, full path on fake services."""

from __future__ import annotations

import asyncio
import copy
from dataclasses import replace
from datetime import datetime, timedelta
import re
from types import SimpleNamespace
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant.common import async_fire_time_changed
from pytest_homeassistant.typing import WebSocketGenerator

from custom_components.voltems.adapter.tou import read_program
from custom_components.voltems.audit.model import EventType
from custom_components.voltems.const import (
    OPT_BATTERY,
    OPT_INSTALLATION,
    OPT_INVERTER,
    OPT_TARIFF,
)
from custom_components.voltems.coordinator import Status
from custom_components.voltems.executor import control as control_module
from custom_components.voltems.executor import guard as guard_module
from custom_components.voltems.executor.checklist import Blocker
from custom_components.voltems.executor.control import (
    GRID_UNKNOWN_GRACE,
    ControlService,
    TargetKind,
)
from custom_components.voltems.executor.guard import GuardEvent, Rejection, WriteRequest
from custom_components.voltems.executor.runtime import RuntimeApplier, RuntimeResult, RuntimeStatus
from custom_components.voltems.executor.tou_writer import TxnStatus, plan_field_writes
from custom_components.voltems.executor.write_order import window_options
from custom_components.voltems.planner.model import (
    DaySchedule,
    SlotCharge,
    ToUProgram,
    ToUSlot,
    WorkMode,
    format_hmm,
    parse_hmm,
)
from custom_components.voltems.planner.schedule_store import AppliedSchedule
from custom_components.voltems.planner.settings import InstallationSettings
from custom_components.voltems.schedule_context import ScheduleContext
from custom_components.voltems.websocket_api import build_payload

from .conftest import BATTERY_OPTIONS, TARIFF_OPTIONS, async_setup_voltems
from .planner.test_auto import PROFILES
from .test_config_flow import suggested_form, to_fields_step


async def call(ws: Any, type_: str, **data: Any) -> dict[str, Any]:
    await ws.send_json_auto_id({"type": f"voltems/{type_}", **data})
    response: dict[str, Any] = await ws.receive_json()
    return response


async def _night_charge_draft(hass: HomeAssistant, entry: Any) -> None:
    """A Manual draft that differs from the inverter: grid charging 0-5 at 90 %."""
    runtime = entry.runtime_data
    ctx = ScheduleContext(hass, entry, runtime)
    draft = ctx.initial_draft()
    charge = replace(ctx.profiles.charge, tou_soc=90)
    hours = tuple(charge if h < 5 else s for h, s in enumerate(draft.hours))
    runtime.schedule.async_set_draft(DaySchedule(hours))


@pytest.mark.usefixtures("locked")
async def test_preview_shows_the_writes_and_why_they_are_blocked(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)
    await _night_charge_draft(hass, entry)
    ws = await hass_ws_client(hass)
    preview = (await call(ws, "control/preview"))["result"]
    assert preview["unlocked"] is False
    assert preview["blocked"][:2] == ["writes_locked", "control_off"]
    calls = preview["tou"]["calls"]
    assert calls, "the changed draft must produce ToU writes"
    assert [c["order"] for c in calls] == list(range(1, len(calls) + 1))
    assert {c["service"] for c in calls} <= {"select.select_option", "number.set_value"}
    assert all(c["data"]["entity_id"] == c["entity_id"] for c in calls)
    safe = (await call(ws, "control/preview", kind="safe"))["result"]
    assert safe["source"] == "safe"

    # Locked: nothing is sent, control cannot start, and no write reached HA.
    sent = (await call(ws, "control/send"))["result"]
    assert sent == {"status": "blocked", "blocked": preview["blocked"], "ok": False}
    enabled = (await call(ws, "control/enable"))["result"]
    assert enabled["enabled"] is False
    assert enabled["blocked"][0] == "writes_locked"
    assert not entry.runtime_data.audit.events([EventType.WRITE])


async def _ready_to_enable(ws: Any) -> None:
    """The checklist items a test cannot meet by itself: a fresh copy and both confirmations."""
    assert (await call(ws, "tou/snapshot", label="przed zmianą"))["success"]
    for item in ("proxmox_snapshot", "present"):
        assert (await call(ws, "control/confirm", item=item, confirmed=True))["success"]


@pytest.fixture
def unlocked(monkeypatch: pytest.MonkeyPatch) -> None:
    # Test only: the production constant stays False (test_writes_stay_locked_until_e4b).
    monkeypatch.setattr(guard_module, "WRITES_UNLOCKED", True)
    monkeypatch.setattr(control_module, "WRITES_UNLOCKED", True)


TIME_ENTITY = re.compile(r"^select\.deye_prog\d_time$")


def _republish_windows(hass: HomeAssistant) -> None:
    """Like the add-on: after a start time moves, every slot gets its new window (D-059)."""
    ids = [f"select.deye_prog{n}_time" for n in range(1, 7)]
    times = []
    for entity_id in ids:
        state = hass.states.get(entity_id)
        minute = parse_hmm(state.state) if state else None
        assert minute is not None
        times.append(minute)
    for index, entity_id in enumerate(ids):
        state = hass.states.get(entity_id)
        assert state is not None
        options = [format_hmm(t) for t in window_options(times, index, 15)]
        hass.states.async_set(entity_id, state.state, {**state.attributes, "options": options})


def _fake_inverter_services(
    hass: HomeAssistant,
    *,
    fail_from: int | None = None,
    ignore: frozenset[str] = frozenset(),
    gate: asyncio.Event | None = None,
    revert: list[str] | None = None,
) -> list[ServiceCall]:
    """Write services that change the states like the add-on (readback then succeeds).

    ``fail_from``: calls from this number on (1-based) raise; ``ignore``: accepted, no change;
    ``gate``: every call waits for it (a slow inverter); ``revert``: start-time entities whose
    next write shows at once, then falls back, with the windows unchanged (D-169).
    """
    calls: list[ServiceCall] = []

    async def handle(service: ServiceCall) -> None:
        if gate is not None:
            await gate.wait()
        calls.append(service)
        if fail_from is not None and len(calls) >= fail_from:
            msg = "mqtt down"
            raise RuntimeError(msg)
        entity_id = service.data["entity_id"]
        if entity_id in ignore:
            return
        old = hass.states.get(entity_id)
        assert old is not None
        if service.service == "set_value":
            value = float(service.data["value"])
            state = str(int(value)) if value.is_integer() else str(value)
        elif service.service == "select_option":
            state = service.data["option"]
        else:
            state = "on" if service.service == "turn_on" else "off"
        hass.states.async_set(entity_id, state, old.attributes)
        if revert and entity_id in revert:
            revert.remove(entity_id)
            hass.loop.call_later(0.01, hass.states.async_set, entity_id, old.state, old.attributes)
            return
        if TIME_ENTITY.match(entity_id):
            _republish_windows(hass)

    for domain, name in (
        ("number", "set_value"),
        ("select", "select_option"),
        ("switch", "turn_on"),
        ("switch", "turn_off"),
    ):
        hass.services.async_register(domain, name, handle)
    return calls


@pytest.mark.usefixtures("unlocked")
async def test_send_writes_exactly_the_preview(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)
    services = _fake_inverter_services(hass)  # after setup: the fixture registers its own
    await _night_charge_draft(hass, entry)
    ws = await hass_ws_client(hass)
    await _ready_to_enable(ws)
    enabled = (await call(ws, "control/enable"))["result"]
    assert enabled == {"enabled": True, "blocked": []}
    preview = (await call(ws, "control/preview"))["result"]
    assert preview["blocked"] == []
    planned = [*preview["tou"]["calls"], *preview["runtime"]["calls"]]

    result = (await call(ws, "control/send"))["result"]
    assert result["tou"] == "committed"
    assert result["tou_written"] == len(preview["tou"]["calls"])
    assert result["tou_reason"] is None
    assert result["runtime"] in ("applied", "nothing_to_do")
    # Black on white: what was called is what the preview listed, in that order.
    assert [(f"{s.domain}.{s.service}", dict(s.data)) for s in services] == [
        (c["service"], c["data"]) for c in planned
    ]
    runtime = entry.runtime_data
    assert runtime.schedule.applied is not None  # the sent program is now the expected one
    assert runtime.tou.report.status.value == "in_sync"
    assert runtime.tou.open_episode is None  # own writes are no external change
    writes = runtime.audit.events([EventType.WRITE], 500)
    assert len(writes) == len(planned)
    assert all(e.params["outcome"] == "sent" for e in writes)

    again = (await call(ws, "control/preview"))["result"]
    assert again["tou"]["calls"] == []
    disabled = (await call(ws, "control/disable", safe_profile=False))["result"]
    assert disabled == {"enabled": False, "result": None}


async def test_daily_limit_is_logged_once_a_day(hass: HomeAssistant, sunsynk_device: str) -> None:
    # D-101: the first refusal of the day becomes a write_limit event (and a notification).
    entry = await async_setup_voltems(hass, sunsynk_device)
    control = entry.runtime_data.control
    day = datetime(2026, 11, 10, 9)
    request = WriteRequest("prog1_capacity", "number.deye_prog1_capacity", 30.0)
    for ts in (day, day + timedelta(minutes=5), day + timedelta(days=1)):
        control._on_guard_event(GuardEvent(ts, "txn", request, Rejection.DAILY_LIMIT.value, "200"))
    limits = [
        e for e in entry.runtime_data.audit.events([EventType.WRITE]) if e.key == "write_limit"
    ]
    assert len(limits) == 2
    assert limits[0].params == {"limit": "200"}


async def test_guard_writes_only_mapped_inverter_entities(
    hass: HomeAssistant, sunsynk_device: str
) -> None:
    # D-107: another integration's entity (e.g. its control switch) is never writable.
    entry = await async_setup_voltems(hass, sunsynk_device)
    control = entry.runtime_data.control
    assert control._mapped("number.deye_prog1_capacity")
    assert not control._mapped("switch.other_integration_control")


@pytest.mark.usefixtures("locked")
async def test_checklist_lists_every_item_while_locked(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)
    await _night_charge_draft(hass, entry)
    ws = await hass_ws_client(hass)
    result = (await call(ws, "control/checklist"))["result"]
    items = {i["key"]: i for i in result["items"]}
    assert list(items) == [
        "writes_unlocked",
        "data_ok",
        "tou_readable",
        "quiet",
        "recent_snapshot",
        "preview",
        "proxmox_snapshot",
        "present",
    ]
    assert result["unlocked"] is False
    assert items["writes_unlocked"]["ok"] is False
    assert items["preview"]["params"]["writes"] > 0
    assert result["blocked"] == [
        "writes_locked",
        "no_recent_snapshot",
        "proxmox_not_confirmed",
        "presence_not_confirmed",
    ]
    # One source of truth: enabling refuses with exactly the unmet items.
    enabled = (await call(ws, "control/enable"))["result"]
    assert enabled == {"enabled": False, "blocked": result["blocked"]}
    assert not entry.runtime_data.audit.events([EventType.WRITE])


@pytest.mark.usefixtures("locked")
async def test_manual_confirmations_last_until_the_end_of_the_day(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)
    ws = await hass_ws_client(hass)
    await _ready_to_enable(ws)
    control = entry.runtime_data.control
    assert control.enable_blockers() == [Blocker.WRITES_LOCKED]
    withdrawn = await call(ws, "control/confirm", item="present", confirmed=False)
    assert withdrawn["result"] == {"item": "present", "confirmed": False}
    assert Blocker.PRESENCE_NOT_CONFIRMED in control.enable_blockers()
    bad = await call(ws, "control/confirm", item="writes_unlocked", confirmed=True)
    assert bad["success"] is False  # only manual items can be confirmed
    # Stored: a reload keeps today's confirmation.
    assert await control.async_load(entry.runtime_data.coordinator.mapping) is False
    assert Blocker.PROXMOX_NOT_CONFIRMED not in control.enable_blockers()
    # Yesterday's confirmation does not count.
    yesterday = (dt_util.now() - timedelta(days=1)).date().isoformat()
    control._confirmed = {"proxmox_snapshot": yesterday}
    assert Blocker.PROXMOX_NOT_CONFIRMED in control.enable_blockers()


# ── test write of one field (D-106) ───────────────────────────────────

CAPACITY = "number.deye_prog1_capacity"


def _calls(services: list[ServiceCall]) -> list[tuple[str, dict[str, Any]]]:
    return [(f"{s.domain}.{s.service}", dict(s.data)) for s in services]


@pytest.mark.usefixtures("locked")
async def test_probe_preview_while_locked_shows_the_call_and_why_it_is_blocked(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)
    ws = await hass_ws_client(hass)
    listing = (await call(ws, "control/probe_preview"))["result"]
    fields = {f["field"]: f for f in listing["fields"]}
    assert "prog1_capacity" in fields
    assert "work_mode" in fields
    assert listing["holds"] == [0, 5, 15, 30]
    assert listing["blocked"][:2] == ["writes_locked", "control_off"]
    before = float(fields["prog1_capacity"]["state"])
    preview = (await call(ws, "control/probe_preview", field="prog1_capacity", value=35))["result"]
    assert preview["error"] is None
    assert [(c["role"], c["service"], c["data"]) for c in preview["calls"]] == [
        ("write", "number.set_value", {"entity_id": CAPACITY, "value": 35.0}),
        ("restore", "number.set_value", {"entity_id": CAPACITY, "value": before}),
    ]
    bad = (await call(ws, "control/probe_preview", field="prog1_capacity", value="35"))["result"]
    assert bad["error"] == "wrong_type"
    refused = (await call(ws, "control/probe", field="prog1_capacity", value=35))["result"]
    assert refused == {"status": "blocked", "blocked": listing["blocked"]}
    assert not entry.runtime_data.audit.events([EventType.WRITE])


async def _enabled(hass: HomeAssistant, ws: Any) -> None:
    await _ready_to_enable(ws)
    assert (await call(ws, "control/enable"))["result"]["enabled"] is True


@pytest.mark.usefixtures("unlocked")
async def test_probe_writes_confirms_and_restores_exactly_the_preview(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)
    services = _fake_inverter_services(hass)
    ws = await hass_ws_client(hass)
    await _enabled(hass, ws)
    before = hass.states.get(CAPACITY).state  # type: ignore[union-attr]
    preview = (await call(ws, "control/probe_preview", field="prog1_capacity", value=35))["result"]
    assert preview["blocked"] == []
    result = (await call(ws, "control/probe", field="prog1_capacity", value=35))["result"]
    assert result["status"] == "restored"
    assert _calls(services) == [(c["service"], c["data"]) for c in preview["calls"]]
    assert hass.states.get(CAPACITY).state == before  # type: ignore[union-attr]
    audit = entry.runtime_data.audit
    (done,) = [e for e in audit.events([EventType.TXN]) if e.key == "probe_restored"]
    assert done.params == {
        "field": "prog1_capacity",
        "entity_id": CAPACITY,
        "value": "35",
        "before": before,
        "reason": "",
    }
    assert entry.runtime_data.tou.open_episode is None  # own writes, not external


@pytest.mark.usefixtures("unlocked")
async def test_experimental_preset_sends_after_a_test_write_of_every_domain(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    """D-158: control may be on, but nothing is sent before each write domain was probed."""
    entry = await async_setup_voltems(hass, sunsynk_device)
    control = entry.runtime_data.control
    control._experimental = True  # as for ha-solarman or ESPHome Lewa-Reka
    _fake_inverter_services(hass)
    ws = await hass_ws_client(hass)
    await _enabled(hass, ws)

    listing = (await call(ws, "control/probe_preview"))["result"]
    assert listing["verification"] == {
        "experimental": True,
        "missing": ["number", "select", "switch"],
    }
    assert "preset_not_verified" in (await call(ws, "control/preview"))["result"]["blocked"]
    sent = (await call(ws, "control/send"))["result"]
    assert sent["status"] == "blocked"
    assert "preset_not_verified" in sent["blocked"]

    probes = (("prog1_capacity", 35), ("solar_export", True), ("prog1_charge", "Allow Gen"))
    for field, value in probes:
        result = (await call(ws, "control/probe", field=field, value=value))["result"]
        assert result["status"] == "restored", result

    listing = (await call(ws, "control/probe_preview"))["result"]
    assert listing["verification"]["missing"] == []
    assert "preset_not_verified" not in (await call(ws, "control/preview"))["result"]["blocked"]
    # Kept across a restart, for this mapping only.
    stored = control._data()["verified"]
    assert stored["domains"] == ["number", "select", "switch"]


@pytest.mark.usefixtures("unlocked")
async def test_probe_without_readback_is_rolled_back(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)
    services = _fake_inverter_services(hass, ignore=frozenset({CAPACITY}))
    ws = await hass_ws_client(hass)
    await _enabled(hass, ws)
    entry.runtime_data.control.probe._timeout = 0.05
    result = (await call(ws, "control/probe", field="prog1_capacity", value=35))["result"]
    assert (result["status"], result["reason"]) == ("rolled_back", "readback_timeout")
    assert len(services) == 2  # the write and the restore, written anyway
    assert not entry.runtime_data.control.tou_policy.paused


@pytest.mark.usefixtures("unlocked")
async def test_failed_restore_escalates_and_pauses_repairs(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)
    _fake_inverter_services(hass, fail_from=2)  # the write lands, the restore call fails
    ws = await hass_ws_client(hass)
    await _enabled(hass, ws)
    result = (await call(ws, "control/probe", field="prog1_capacity", value=35))["result"]
    assert (result["status"], result["reason"]) == ("failed", "sink_error")
    assert hass.states.get(CAPACITY).state == "35"  # type: ignore[union-attr]
    control = entry.runtime_data.control
    assert control.tou_policy.paused
    assert control.runtime_policy.paused
    (failed,) = [
        e for e in entry.runtime_data.audit.events([EventType.ERROR]) if e.key == "probe_failed"
    ]
    assert failed.params["value"] == "35"
    assert failed.params["reason"] == "sink_error"


@pytest.mark.usefixtures("unlocked")
async def test_held_probe_blocks_sends_until_restored(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)
    services = _fake_inverter_services(hass)
    ws = await hass_ws_client(hass)
    await _enabled(hass, ws)
    before = hass.states.get(CAPACITY).state  # type: ignore[union-attr]
    result = (await call(ws, "control/probe", field="prog1_capacity", value=35, hold_min=5))[
        "result"
    ]
    assert result["status"] == "holding"
    assert result["restore_at"] is not None
    assert hass.states.get(CAPACITY).state == "35"  # type: ignore[union-attr]
    preview = (await call(ws, "control/preview"))["result"]
    assert "probe_active" in preview["blocked"]
    listing = (await call(ws, "control/probe_preview"))["result"]
    assert listing["holding"]["field"] == "prog1_capacity"
    control = entry.runtime_data.control
    await control._tick(dt_util.utcnow())
    assert len(services) == 1  # the 60 s check waits: it does not repair the test value
    released = (await call(ws, "control/probe_release"))["result"]["result"]
    assert released["status"] == "restored"
    assert hass.states.get(CAPACITY).state == before  # type: ignore[union-attr]
    assert control.probe.holding is None
    assert (await call(ws, "control/probe_release"))["result"] == {"result": None}


@pytest.mark.usefixtures("unlocked")
async def test_hold_ends_by_itself_and_switching_off_restores_first(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)
    _fake_inverter_services(hass)
    ws = await hass_ws_client(hass)
    await _enabled(hass, ws)
    control = entry.runtime_data.control
    before = hass.states.get(CAPACITY).state  # type: ignore[union-attr]
    await call(ws, "control/probe", field="prog1_capacity", value=35, hold_min=5)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=6))
    await hass.async_block_till_done()
    assert hass.states.get(CAPACITY).state == before  # type: ignore[union-attr]
    assert control.probe.holding is None

    await call(ws, "control/probe", field="prog1_capacity", value=40, hold_min=15)
    disabled = (await call(ws, "control/disable", safe_profile=False))["result"]
    assert disabled["enabled"] is False
    assert hass.states.get(CAPACITY).state == before  # type: ignore[union-attr]
    keys = [e.key for e in entry.runtime_data.audit.events([EventType.TXN], 50)]
    assert keys.count("probe_restored") == 2


PENDING = {
    "field": "prog1_capacity",
    "entity_id": CAPACITY,
    "before": 20.0,
    "after": 35.0,
    "hold_min": 15,
}


def _set_capacity(hass: HomeAssistant, value: str) -> None:
    old = hass.states.get(CAPACITY)
    assert old is not None
    hass.states.async_set(CAPACITY, value, old.attributes)


async def _restarted_during_a_hold(
    hass: HomeAssistant, entry: Any, *, enabled: bool = True
) -> ControlService:
    """The control state as a restart in the middle of a hold leaves it (control restored)."""
    control: ControlService = entry.runtime_data.control
    data = {"enabled": enabled, "armed": False, "confirmed": {}, "probe": PENDING}
    await control._store.async_save(data)
    entry.runtime_data.controls.control_enabled = False  # a fresh start
    if await control.async_load(entry.runtime_data.coordinator.mapping):
        assert await control.async_enable(restore=True) == []
    return control


def _not_restored(entry: Any) -> list[dict[str, Any]]:
    events = entry.runtime_data.audit.events([EventType.ERROR])
    return [e.params for e in events if e.key == "probe_not_restored"]


@pytest.mark.usefixtures("unlocked")
async def test_restart_during_a_hold_restores_the_test_value(
    hass: HomeAssistant, sunsynk_device: str, hass_storage: dict[str, Any]
) -> None:
    # Review of hacs/default#16217: the stored probe still holds the previous value; while
    # the inverter shows the test value, it is written back (D-160).
    entry = await async_setup_voltems(hass, sunsynk_device)
    services = _fake_inverter_services(hass)
    _set_capacity(hass, "35")
    control = await _restarted_during_a_hold(hass, entry)
    await control._tick(dt_util.utcnow())
    assert [(c.service, c.data["value"]) for c in services] == [("set_value", 20.0)]
    assert hass.states.get(CAPACITY).state == "20"  # type: ignore[union-attr]
    keys = [e.key for e in entry.runtime_data.audit.events([EventType.TXN])]
    assert "probe_restored" in keys
    assert _not_restored(entry) == []
    await hass.async_block_till_done()
    assert hass_storage["voltems.control"]["data"]["probe"] is None
    await control._tick(dt_util.utcnow())
    assert len(services) == 1  # done once


@pytest.mark.usefixtures("unlocked")
async def test_restart_during_a_hold_writes_nothing_unless_the_test_value_is_there(
    hass: HomeAssistant, sunsynk_device: str
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)
    services = _fake_inverter_services(hass)
    # Already back: nothing to do, nothing to report.
    _set_capacity(hass, "20")
    control = await _restarted_during_a_hold(hass, entry)
    await control._tick(dt_util.utcnow())
    assert services == []
    assert _not_restored(entry) == []

    # Changed since (by the user): not overwritten, reported once.
    _set_capacity(hass, "50")
    control = await _restarted_during_a_hold(hass, entry)
    await control._tick(dt_util.utcnow())
    await control._tick(dt_util.utcnow())
    assert services == []
    assert _not_restored(entry) == [
        {
            "field": "prog1_capacity",
            "entity_id": CAPACITY,
            "value": "35",
            "before": "20",
            "reason": "changed",
        }
    ]

    # Control did not come back on: the guard writes nothing, so it is reported.
    _set_capacity(hass, "35")
    control = await _restarted_during_a_hold(hass, entry, enabled=False)
    await control._tick(dt_util.utcnow())
    assert services == []
    assert _not_restored(entry)[0]["reason"] == "control_off"


@pytest.mark.usefixtures("unlocked")
async def test_restart_during_a_hold_waits_for_the_entity(
    hass: HomeAssistant, sunsynk_device: str, hass_storage: dict[str, Any]
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)
    services = _fake_inverter_services(hass)
    _set_capacity(hass, "unavailable")
    control = await _restarted_during_a_hold(hass, entry)
    start = dt_util.utcnow()
    await control._tick(start + timedelta(minutes=1))
    assert services == []
    assert _not_restored(entry) == []
    # Saving the control state meanwhile (control restored on setup) keeps the pending restore.
    await control._async_save()
    assert hass_storage["voltems.control"]["data"]["probe"] == PENDING
    _set_capacity(hass, "35")
    await control._tick(start + timedelta(minutes=2))
    assert [c.data["value"] for c in services] == [20.0]

    # Never readable within the wait: reported, nothing written.
    _set_capacity(hass, "unavailable")
    control = await _restarted_during_a_hold(hass, entry)
    await control._tick(start + timedelta(minutes=11))
    assert len(services) == 1
    assert [p["reason"] for p in _not_restored(entry)] == ["unreadable"]


@pytest.mark.usefixtures("unlocked")
async def test_reload_during_a_hold_restores_first(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    # Every saved setting reloads the entry: the held test write goes back before it unloads.
    entry = await async_setup_voltems(hass, sunsynk_device)
    services = _fake_inverter_services(hass)
    ws = await hass_ws_client(hass)
    await _enabled(hass, ws)
    before = hass.states.get(CAPACITY).state  # type: ignore[union-attr]
    await call(ws, "control/probe", field="prog1_capacity", value=35, hold_min=15)
    assert hass.states.get(CAPACITY).state == "35"  # type: ignore[union-attr]
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(CAPACITY).state == before  # type: ignore[union-attr]
    assert len(services) == 2
    keys = [e.key for e in entry.runtime_data.audit.events([EventType.TXN])]
    assert "probe_restored" in keys
    assert _not_restored(entry) == []


# ── D-108: nothing automatic before the first send; restore after a restart ──


@pytest.mark.usefixtures("unlocked")
async def test_switching_on_writes_nothing_until_the_first_send(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)
    services = _fake_inverter_services(hass)
    await _night_charge_draft(hass, entry)
    ws = await hass_ws_client(hass)
    await _enabled(hass, ws)
    control: ControlService = entry.runtime_data.control

    def armed() -> bool:  # read anew each time (mypy would narrow the property)
        return control.armed

    assert armed() is False
    assert (await call(ws, "control/preview"))["result"]["armed"] is False
    for _ in range(3):
        await control._tick(dt_util.utcnow())  # a "new hour" each time: nothing is written
    assert not services
    assert not entry.runtime_data.audit.events([EventType.TXN])

    result = (await call(ws, "control/send"))["result"]
    assert result["tou"] == "committed"
    assert armed() is True
    sent = len(services)
    control._applied_hour = None  # the next hour is due
    await control._tick(dt_util.utcnow())
    runs = [
        e
        for e in entry.runtime_data.audit.events([EventType.TXN], 50)
        if e.params["kind"] == "runtime"
    ]
    assert len(runs) == 2  # the send's and the hourly one (in sync: nothing to do)
    assert len(services) == sent

    await call(ws, "control/disable", safe_profile=False)
    assert armed() is False
    await _enabled(hass, ws)
    assert armed() is False  # switching on again waits for a send again


GRID = "binary_sensor.deye_grid_connected"


@pytest.mark.usefixtures("unlocked")
async def test_unknown_grid_after_a_restart_is_not_reported(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    # D-144: the add-on's entities are unavailable for a minute after every HA restart.
    entry = await async_setup_voltems(hass, sunsynk_device)
    ws = await hass_ws_client(hass)
    await _enabled(hass, ws)
    control: ControlService = entry.runtime_data.control
    hass.states.async_set(GRID, "unknown")
    for _ in range(3):
        await control._tick(dt_util.utcnow())
    hass.states.async_set(GRID, "on")
    await control._tick(dt_util.utcnow())
    events = entry.runtime_data.audit.events([EventType.CONTROL_CHANGE, EventType.ERROR])
    assert not [e for e in events if "grid" in e.key]


@pytest.mark.usefixtures("unlocked")
async def test_off_grid_stops_every_write_and_is_logged_once(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    # D-144: a blackout freezes control; the grid coming back resumes it.
    entry = await async_setup_voltems(hass, sunsynk_device)
    services = _fake_inverter_services(hass)
    await _night_charge_draft(hass, entry)
    ws = await hass_ws_client(hass)
    await _enabled(hass, ws)
    control: ControlService = entry.runtime_data.control
    assert (await call(ws, "control/send"))["result"]["tou"] == "committed"
    sent = len(services)

    hass.states.async_set(GRID, "off")
    preview = (await call(ws, "control/preview"))["result"]
    assert "off_grid" in preview["blocked"]
    assert (await call(ws, "control/send"))["result"]["status"] == "blocked"
    control._applied_hour = None  # an hourly apply would be due
    for _ in range(3):
        await control._tick(dt_util.utcnow())
    assert len(services) == sent  # nothing written off-grid

    hass.states.async_set(GRID, "unavailable")
    await control._tick(dt_util.utcnow())
    assert "grid_unknown" in (await call(ws, "control/preview"))["result"]["blocked"]
    assert len(services) == sent  # fail-closed at once
    assert control._grid_unknown_since is not None
    control._grid_unknown_since -= GRID_UNKNOWN_GRACE  # ... but logged only when it lasts
    await control._tick(dt_util.utcnow())

    hass.states.async_set(GRID, "on")
    await control._tick(dt_util.utcnow())
    keys = [
        e.key
        for e in entry.runtime_data.audit.events([EventType.CONTROL_CHANGE, EventType.ERROR])
        if "grid" in e.key
    ]
    assert keys == ["control_grid_back", "control_grid_unknown", "control_off_grid"]  # newest first


@pytest.mark.usefixtures("unlocked")
async def test_restore_after_restart_needs_only_the_safety_conditions(
    hass: HomeAssistant, sunsynk_device: str
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)
    control = entry.runtime_data.control
    await control._store.async_save({"enabled": True, "armed": True, "confirmed": {}})
    assert await control.async_load(entry.runtime_data.coordinator.mapping) is True
    # No copy, no confirmations today: still restored (the checklist is for taking over).
    assert control.enable_blockers()
    assert await control.async_enable(restore=True) == []
    assert control.armed is True
    keys = [e.key for e in entry.runtime_data.audit.events([EventType.CONTROL_CHANGE])]
    assert keys[0] == "control_restored"  # newest first; not "control_enabled" (D-114)


def _stored(data: dict[str, Any]) -> dict[str, Any]:
    return {"version": 1, "key": "voltems.control", "data": data}


@pytest.mark.usefixtures("unlocked")
async def test_removing_the_integration_turns_control_off_for_a_new_entry(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
    hass_storage: dict[str, Any],
) -> None:
    # Review of hacs/default#16217: the control state outlived the entry, so adding VoltEMS
    # again switched control back on, armed, and wrote the old schedule's hourly globals.
    entry = await async_setup_voltems(hass, sunsynk_device)
    services = _fake_inverter_services(hass)
    ws = await hass_ws_client(hass)
    await _enabled(hass, ws)
    await _night_charge_draft(hass, entry)
    await call(ws, "control/send")
    assert entry.runtime_data.control.armed is True
    assert entry.runtime_data.schedule.applied is not None
    await hass.async_block_till_done()

    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    removed = {
        "voltems.control",
        "voltems.schedule",
        "voltems.plan",
        "voltems.plan_history",
        "voltems.inverter_snapshots",
    }
    assert removed.isdisjoint(hass_storage)
    assert "voltems.audit" in hass_storage

    written = len(services)
    new = await async_setup_voltems(hass, sunsynk_device)
    assert new.runtime_data.controls.control_enabled is False
    assert new.runtime_data.schedule.applied is None
    await new.runtime_data.control._tick(dt_util.utcnow())
    assert len(services) == written


async def _through_wizard(hass: HomeAssistant, device_id: str) -> Any:
    """Add VoltEMS with the HA wizard, then finish the setup like the panel does."""
    result = await to_fields_step(hass, device_id)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], suggested_form(result)
    )
    await hass.async_block_till_done()
    entry = result["result"]
    options = {
        **entry.options,
        OPT_BATTERY: BATTERY_OPTIONS,
        OPT_TARIFF: TARIFF_OPTIONS,
        OPT_INSTALLATION: InstallationSettings(WorkMode.ZERO_EXPORT_LOAD).to_dict(),
    }
    hass.config_entries.async_update_entry(entry, options=options)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    return entry


@pytest.mark.usefixtures("unlocked")
async def test_wizard_removes_the_control_state_left_by_1_0_8(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
    hass_storage: dict[str, Any],
) -> None:
    # Approval of hacs/default#16217: up to 1.0.8 a removal left the stores, and their control
    # file has no entry id, so it passed as the new entry's own and control came back on.
    entry = await async_setup_voltems(hass, sunsynk_device)
    services = _fake_inverter_services(hass)
    ws = await hass_ws_client(hass)
    await _enabled(hass, ws)
    await _night_charge_draft(hass, entry)
    await call(ws, "control/send")
    await entry.runtime_data.schedule.async_flush()
    await hass.async_block_till_done()
    left = {
        key: copy.deepcopy(hass_storage[key]) for key in ("voltems.control", "voltems.schedule")
    }
    in_1_0_8 = ("enabled", "confirmed", "armed", "probe", "writes", "verified")
    control = left["voltems.control"]
    control["data"] = {key: control["data"][key] for key in in_1_0_8}
    assert control["data"]["enabled"] is True
    assert control["data"]["armed"] is True
    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    hass_storage.update(left)

    written = len(services)
    new = await _through_wizard(hass, sunsynk_device)
    assert new.runtime_data.controls.control_enabled is False
    assert new.runtime_data.schedule.applied is None
    await new.runtime_data.control._tick(dt_util.utcnow())
    assert len(services) == written


@pytest.mark.usefixtures("unlocked")
async def test_wizard_finished_twice_keeps_the_running_entry_state(
    hass: HomeAssistant, sunsynk_device: str, hass_storage: dict[str, Any]
) -> None:
    # Two wizards open at once: the late one is refused and must not wipe the entry's stores.
    late = await to_fields_step(hass, sunsynk_device)
    entry = await async_setup_voltems(hass, sunsynk_device)
    await entry.runtime_data.control._async_save()
    result = await hass.config_entries.flow.async_configure(late["flow_id"], suggested_form(late))
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "single_instance_allowed"
    assert hass_storage["voltems.control"]["data"]["entry_id"] == entry.entry_id


@pytest.mark.usefixtures("unlocked")
async def test_control_state_of_another_entry_is_ignored(
    hass: HomeAssistant, sunsynk_device: str, hass_storage: dict[str, Any]
) -> None:
    # A store the removal missed (or brought back from a backup) belongs to another entry.
    today = dt_util.now().date().isoformat()
    hass_storage["voltems.control"] = _stored(
        {
            "entry_id": "removed",
            "enabled": True,
            "armed": True,
            "confirmed": {},
            "writes": {"day": today, "count": 7},
        }
    )
    entry = await async_setup_voltems(hass, sunsynk_device)
    await hass.async_block_till_done()
    control = entry.runtime_data.control
    assert entry.runtime_data.controls.control_enabled is False
    assert control.armed is False
    assert control.guard.counter[1] == 7  # the inverter's daily limit still counts


@pytest.mark.usefixtures("unlocked")
async def test_switch_shows_control_restored_on_setup(
    hass: HomeAssistant, sunsynk_device: str, hass_storage: dict[str, Any]
) -> None:
    # 25.11: after a reload the switch showed "off" until the next poll (about 45 s).
    hass_storage["voltems.control"] = {
        "version": 1,
        "key": "voltems.control",
        "data": {"enabled": True, "armed": True, "confirmed": {}},
    }
    await async_setup_voltems(hass, sunsynk_device)
    await hass.async_block_till_done()
    state = hass.states.get("switch.voltems_control")
    assert state is not None
    assert state.state == "on"


@pytest.mark.usefixtures("unlocked")
@pytest.mark.usefixtures("unlocked")
async def test_send_sets_the_day_grid_charge_current_outside_charge_hours(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    # 27.11 (D-137): the inverter kept the previous draft's current (75 A on the reference), the new
    # draft charges at one current all night. A send, also outside the charge hours, sets it.
    entity = "number.deye_grid_charge_battery_current"
    old = hass.states.get(entity)
    assert old is not None
    hass.states.async_set(entity, "60", old.attributes)  # before VoltEMS: not an external change
    entry = await async_setup_voltems(hass, sunsynk_device)
    services = _fake_inverter_services(hass)
    ctx = ScheduleContext(hass, entry, entry.runtime_data)
    want = 100.0
    charge = replace(ctx.profiles.charge, tou_soc=90, grid_charge=True, grid_charge_current_a=want)
    normal = ctx.profiles.normal
    entry.runtime_data.schedule.async_set_draft(
        DaySchedule(tuple(charge if h < 5 else normal for h in range(24)))
    )
    ws = await hass_ws_client(hass)
    await _enabled(hass, ws)
    preview = (await call(ws, "control/preview"))["result"]
    current = [c for c in preview["runtime"]["calls"] if c["entity_id"] == entity]
    assert len(current) == 1
    assert float(current[0]["data"]["value"]) == want
    await call(ws, "control/send")
    assert any(s.data["entity_id"] == entity for s in services)
    state = hass.states.get(entity)
    assert state is not None
    assert float(state.state) == want
    assert (await call(ws, "control/preview"))["result"]["runtime"]["calls"] == []


@pytest.mark.usefixtures("unlocked")
async def test_sale_hour_logs_the_price_and_the_thresholds(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 28.11 (D-138): a sale started at about 0.96 PLN/kWh and nobody could see why afterwards.
    entry = await async_setup_voltems(hass, sunsynk_device)
    _fake_inverter_services(hass)
    runtime = entry.runtime_data
    sell = {"price": 0.96}

    def day(date: Any) -> list[SimpleNamespace]:
        start = dt_util.start_of_local_day(date)
        return [
            SimpleNamespace(
                start=dt_util.as_utc(start + timedelta(hours=h)),
                buy_final_pln_kwh=0.59,
                sell_final_pln_kwh=sell["price"],
                buy_distribution_pln_kwh=0.15,
                zone=None,
            )
            for h in range(24)
        ]

    monkeypatch.setattr(runtime.prices, "day", day)
    monkeypatch.setattr(ScheduleContext, "sell_floors", lambda *_a, **_k: [1.2] * 24)
    ctx = ScheduleContext(hass, entry, runtime)
    sale = replace(ctx.profiles.sell, tou_soc=20, sell_stop_soc=20, min_sell_price=1.1)
    runtime.schedule.async_set_draft(DaySchedule((sale,) * 24))
    ws = await hass_ws_client(hass)
    await _enabled(hass, ws)

    def last_sale() -> Any:
        events = runtime.audit.events([EventType.PLAN], 50)
        return next(e for e in events if e.key.startswith("sale_hour_"))

    await call(ws, "control/send")
    blocked = last_sale()
    assert blocked.key == "sale_hour_blocked"
    assert blocked.params["price"] == 0.96
    assert blocked.params["min"] == 1.1
    assert blocked.params["floor"] == 1.2
    assert blocked.params["hour"] == dt_util.now().hour

    sell["price"] = 1.5
    await call(ws, "control/send")
    started = last_sale()
    assert started.key == "sale_hour_started"
    assert (started.params["price"], started.params["stop"]) == (1.5, 20)

    # Another send within the hour with the same outcome is not logged again (D-140).
    def sales() -> int:
        return len([e for e in runtime.audit.events([EventType.PLAN], 50) if "sale_" in e.key])

    count = sales()
    await call(ws, "control/send")
    assert sales() == count


def _fresh_auto(runtime: Any) -> None:
    """AUTO's plan as made by a successful run just now (sendable, D-155)."""
    runtime.auto.error = None
    runtime.auto.valid_at = dt_util.utcnow()


@pytest.mark.usefixtures("unlocked")
async def test_auto_with_control_sends_its_schedule_when_it_matters(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
) -> None:
    # D-139: AUTO's adopted plan reached the inverter only by "Wyślij"; the ToU program stayed
    # on the last send while the hourly globals followed the new plan.
    await hass.config.async_set_time_zone("Europe/Warsaw")
    entry = await async_setup_voltems(hass, sunsynk_device)
    services = _fake_inverter_services(hass)
    ws = await hass_ws_client(hass)
    await _enabled(hass, ws)
    await call(ws, "control/send")  # armed, the Manual draft is the sent schedule
    freezer.move_to("2026-12-02 10:10:00+01:00")  # after the login (the token would expire)
    runtime = entry.runtime_data
    control = runtime.control
    applied = runtime.schedule.applied
    assert applied is not None
    base = applied.hours.hours

    def auto_with(**changes: int) -> DaySchedule:
        hours = list(base)
        for hour, soc in changes.items():
            index = int(hour[1:])
            hours[index] = replace(hours[index], tou_soc=soc)
        return DaySchedule(tuple(hours))

    def sent_keys() -> list[str]:
        return [e.key for e in runtime.audit.events([EventType.PLAN], 50) if "auto_s" in e.key]

    async def tick() -> None:  # with a plan of a recent successful run (D-155)
        _fresh_auto(runtime)
        await control._tick(dt_util.utcnow())

    runtime.controls.mode = "auto"
    runtime.auto.schedule = auto_with(h10=60, h11=60)
    before = len(services)
    await tick()
    assert len(services) > before, "the current hour differs: sent at once"
    assert runtime.schedule.applied is not None
    assert runtime.schedule.applied.hours == runtime.auto.schedule
    assert sent_keys() == ["auto_sent"]
    kinds = {e.params["kind"] for e in runtime.audit.events([EventType.TXN], 50)}
    assert "auto_tou" in kinds

    before = len(services)
    await tick()
    assert len(services) == before  # in sync: nothing

    runtime.auto.schedule = auto_with(h10=60, h11=60, h16=70)
    await tick()
    assert len(services) == before  # only a later hour differs: waits

    runtime.auto.schedule = auto_with(h10=65, h11=65)  # still within six ranges
    freezer.move_to("2026-12-02 10:20:00+01:00")
    await tick()
    assert len(services) == before  # 10 min after the last AUTO send: too soon

    freezer.move_to("2026-12-02 10:59:00+01:00")
    await tick()
    assert len(services) == before  # the hour edge

    freezer.move_to("2026-12-02 10:45:00+01:00")
    await tick()
    assert len(services) > before
    assert runtime.schedule.applied.hours == runtime.auto.schedule
    assert sent_keys() == ["auto_sent", "auto_sent"]


@pytest.mark.usefixtures("unlocked")
async def test_start_time_the_inverter_reverted_is_written_again(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    # D-169, 25.12 02:22: prog2 fell back while prog3 waited for its window. The revert is an
    # event of another entity than the one waited for.
    entry = await async_setup_voltems(hass, sunsynk_device)
    control = entry.runtime_data.control
    revert: list[str] = []
    services = _fake_inverter_services(hass, revert=revert)
    ws = await hass_ws_client(hass)
    await _enabled(hass, ws)
    entities = control._entities()
    assert entities is not None
    current = read_program(control.io.read, entities)
    assert current is not None
    starts = (0, 60, 120, 240, 360, 420)
    target = ToUProgram(
        tuple(replace(s, start_min=m) for s, m in zip(current.slots, starts, strict=True))
    )
    first = plan_field_writes(current, target, entities)[0]
    revert.append(first.entity_id)
    result = await control._writers(entities)[0].async_write(target)
    control._audit_tou("tou", result)
    assert result.status is TxnStatus.COMMITTED
    assert read_program(control.io.read, entities) == target
    assert [w.field for w in result.retried] == [first.field]
    assert [c.data["entity_id"] for c in services].count(first.entity_id) == 2
    logged = entry.runtime_data.audit.events([EventType.TXN], 1)[0]
    assert logged.details == {"retried": [first.field]}


@pytest.mark.usefixtures("unlocked")
async def test_auto_sends_pause_after_failures_and_say_so_once(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await hass.config.async_set_time_zone("Europe/Warsaw")
    entry = await async_setup_voltems(hass, sunsynk_device)
    _fake_inverter_services(hass)
    ws = await hass_ws_client(hass)
    await _enabled(hass, ws)
    await call(ws, "control/send")
    runtime = entry.runtime_data
    control = runtime.control
    applied = runtime.schedule.applied
    assert applied is not None
    hours = list(applied.hours.hours)
    hours[10] = replace(hours[10], tou_soc=60)
    runtime.controls.mode = "auto"
    runtime.auto.schedule = DaySchedule(tuple(hours))

    async def refused(*_a: Any, **_k: Any) -> dict[str, Any]:
        return {"status": "blocked", "blocked": ["lock_active"]}

    monkeypatch.setattr(control, "async_send", refused)
    for minute in ("10:05", "10:36", "11:10", "11:45", "12:20"):
        freezer.move_to(f"2026-12-02 {minute}:00+01:00")
        runtime.auto.schedule = DaySchedule(
            tuple(
                replace(h, tou_soc=60) if i == dt_util.now().hour else h
                for i, h in enumerate(applied.hours.hours)
            )
        )
        _fresh_auto(runtime)
        await control._tick(dt_util.utcnow())
    keys = [e.key for e in runtime.audit.events(None, 100) if e.key.startswith("auto_send")]
    assert keys.count("auto_send_failed") == 3
    assert keys.count("auto_send_paused") == 1


async def test_editing_the_draft_writes_nothing_until_it_is_sent(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    # D-114 (15.11): a saved draft changed the grid charge current within a minute, before
    # any send. In Manual the hourly check follows the last sent schedule, never the draft.
    entry = await async_setup_voltems(hass, sunsynk_device)
    services = _fake_inverter_services(hass)
    ws = await hass_ws_client(hass)
    await _enabled(hass, ws)
    assert (await call(ws, "control/send"))["result"]["tou"] in ("committed", "nothing_to_do")
    sent = len(services)
    runtime = entry.runtime_data
    hour = dt_util.now().hour
    draft = runtime.schedule.draft or ScheduleContext(hass, entry, runtime).initial_draft()
    changed = replace(draft.hours[hour], export_limit_w=1000)
    runtime.schedule.async_set_draft(
        DaySchedule(tuple(changed if h == hour else s for h, s in enumerate(draft.hours)))
    )
    control = runtime.control
    control._applied_hour = None  # even a due hour applies the sent schedule, not the draft
    await control._tick(dt_util.utcnow())
    assert len(services) == sent
    preview = (await call(ws, "control/preview"))["result"]
    assert preview["runtime"]["calls"], "the draft differs: a send would write it"
    await call(ws, "control/send")
    assert len(services) > sent
    applied = runtime.schedule.applied
    assert applied is not None
    assert (
        applied.hours.hours[hour].export_limit_w == 1000
    )  # globals-only change is recorded as sent


@pytest.mark.usefixtures("unlocked")
async def test_marking_as_set_is_refused_while_control_is_on(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    # D-116: with control on the marked schedule is enforced by the 60 s check, so marking
    # would write it without the preview. Only "Wyślij" applies a schedule then.
    await async_setup_voltems(hass, sunsynk_device)
    ws = await hass_ws_client(hass)
    await _enabled(hass, ws)
    refused = await call(ws, "schedule/mark_applied")
    assert refused["success"] is False
    assert refused["error"]["code"] == "control_on"
    await call(ws, "control/disable", safe_profile=False)
    assert (await call(ws, "schedule/mark_applied"))["success"] is True


async def test_hourly_check_runs_one_second_past_the_hour(
    hass: HomeAssistant,
    sunsynk_device: str,
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The 60 s interval runs from setup; new hour's globals must not wait for it."""
    runs: list[datetime] = []

    async def record(self: ControlService, now: datetime) -> None:
        runs.append(now)

    monkeypatch.setattr(ControlService, "_run_tick", record)
    freezer.move_to("2026-11-19 12:59:20+01:00")  # the interval then fires at XX:XX:20
    await async_setup_voltems(hass, sunsynk_device)

    freezer.move_to("2026-11-19 13:00:01+01:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert [dt_util.as_utc(r).strftime("%H:%M:%S") for r in runs] == ["12:00:01"]

    freezer.move_to("2026-11-19 13:00:20+01:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert len(runs) == 2  # the 60 s check still runs


async def test_coinciding_checks_run_once(
    hass: HomeAssistant, sunsynk_device: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)
    control: ControlService = entry.runtime_data.control
    gate = asyncio.Event()
    runs = 0

    async def slow(self: ControlService, now: datetime) -> None:
        nonlocal runs
        runs += 1
        await gate.wait()

    monkeypatch.setattr(ControlService, "_run_tick", slow)
    first = hass.async_create_task(control._tick(dt_util.utcnow()))
    await asyncio.sleep(0)
    await control._tick(dt_util.utcnow())  # skipped while the first one runs
    gate.set()
    await first
    assert runs == 1


# ── D-155: fail-closed ticks, honest results, sale stop ─────────────────

SOC = "sensor.deye_battery_soc"
EXPORT = "number.deye_export_limit_power"


@pytest.mark.usefixtures("unlocked")
async def test_stale_data_stops_repairs_and_hourly_globals(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    # 17.12 review: with stale data the hourly check still wrote the export limit.
    entry = await async_setup_voltems(hass, sunsynk_device)
    services = _fake_inverter_services(hass)
    await _night_charge_draft(hass, entry)
    ws = await hass_ws_client(hass)
    await _enabled(hass, ws)
    assert (await call(ws, "control/send"))["result"]["ok"] is True
    runtime = entry.runtime_data
    control: ControlService = runtime.control
    applied = runtime.schedule.applied
    assert applied is not None
    hours = tuple(replace(h, export_limit_w=1000) for h in applied.hours.hours)
    await runtime.schedule.async_set_applied(replace(applied, hours=DaySchedule(hours)))
    sent = len(services)

    good = runtime.coordinator.data
    runtime.coordinator.data = replace(good, status=Status.STALE)
    control._applied_hour = None  # the hourly globals are due
    await control._tick(dt_util.utcnow())
    assert len(services) == sent, "nothing is written on stale data"

    runtime.coordinator.data = good
    await control._tick(dt_util.utcnow())
    assert [c.data["entity_id"] for c in services[sent:]] == [EXPORT]


@pytest.mark.usefixtures("unlocked")
async def test_auto_send_with_failed_globals_is_a_failure(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 17.12 review: ToU "nothing_to_do" + globals "failed" was logged as "auto_sent".
    await hass.config.async_set_time_zone("Europe/Warsaw")
    entry = await async_setup_voltems(hass, sunsynk_device)
    _fake_inverter_services(hass)
    ws = await hass_ws_client(hass)
    await _enabled(hass, ws)
    await call(ws, "control/send")
    freezer.move_to("2026-12-02 10:10:00+01:00")
    runtime = entry.runtime_data
    control = runtime.control
    applied = runtime.schedule.applied
    assert applied is not None

    async def failed(*_a: Any, **_k: Any) -> RuntimeResult:
        return RuntimeResult(RuntimeStatus.FAILED, "readback_timeout")

    monkeypatch.setattr(RuntimeApplier, "async_apply", failed)
    runtime.controls.mode = "auto"
    runtime.auto.schedule = DaySchedule(
        tuple(replace(h, export_limit_w=1000) for h in applied.hours.hours)
    )
    _fresh_auto(runtime)
    await control._tick(dt_util.utcnow())
    assert control.last_result is not None
    assert control.last_result["ok"] is False
    event = next(e for e in runtime.audit.events([EventType.PLAN], 10) if "auto_s" in e.key)
    assert (event.key, event.params["status"]) == ("auto_send_failed", "failed")
    assert control._auto_failures == 1


@pytest.mark.usefixtures("unlocked")
async def test_auto_sends_only_a_plan_of_a_recent_successful_run(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
) -> None:
    await hass.config.async_set_time_zone("Europe/Warsaw")
    entry = await async_setup_voltems(hass, sunsynk_device)
    services = _fake_inverter_services(hass)
    ws = await hass_ws_client(hass)
    await _enabled(hass, ws)
    await call(ws, "control/send")
    freezer.move_to("2026-12-02 10:10:00+01:00")
    runtime = entry.runtime_data
    control = runtime.control
    applied = runtime.schedule.applied
    assert applied is not None
    hours = list(applied.hours.hours)
    hours[10] = replace(hours[10], tou_soc=60)
    runtime.controls.mode = "auto"
    runtime.auto.schedule = DaySchedule(tuple(hours))
    before = len(services)

    runtime.auto.valid_at = None  # restored after a restart, not made by a run yet
    await control._tick(dt_util.utcnow())
    _fresh_auto(runtime)
    runtime.auto.error = "no_prices"  # the last run failed: the old plan is only shown
    await control._tick(dt_util.utcnow())
    runtime.auto.error = None
    runtime.auto.valid_at = dt_util.utcnow() - timedelta(minutes=36)  # the planner stalled
    await control._tick(dt_util.utcnow())
    assert len(services) == before

    _fresh_auto(runtime)
    await control._tick(dt_util.utcnow())
    assert len(services) > before
    sent = runtime.schedule.applied
    assert sent is not None
    assert sent.source == "auto"

    # A newer plan that differs only later waits; the sent one is still AUTO's, so the
    # hourly globals never get the Manual sale margin on top (they did by equality).
    later = list(hours)
    later[18] = replace(later[18], tou_soc=70)
    runtime.auto.schedule = DaySchedule(tuple(later))
    assert control.target(TargetKind.ACTIVE).source == "auto"


def test_applied_schedule_keeps_its_source_and_reads_old_data_as_manual() -> None:
    hours = DaySchedule((PROFILES.normal,) * 24)
    program = ToUProgram(tuple(ToUSlot(m, 20, 8000, SlotCharge.NONE) for m in range(0, 1440, 240)))
    auto = AppliedSchedule(hours, program, dt_util.utcnow(), "auto")
    assert AppliedSchedule.from_dict(auto.to_dict()) == auto
    old = {k: v for k, v in auto.to_dict().items() if k != "source"}
    assert AppliedSchedule.from_dict(old).source == "manual"
    with pytest.raises(ValueError, match="unknown source"):
        AppliedSchedule.from_dict({**auto.to_dict(), "source": "safe"})


@pytest.mark.usefixtures("unlocked")
async def test_sale_stop_switches_to_normal_once_and_stays_for_the_hour(
    freezer: FrozenDateTimeFactory,
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 17.12 review: a SOC around the stop flipped the work mode as "repairs"; three in an hour
    # paused every repair with an error. Reaching the stop is an expected change (D-155).
    await hass.config.async_set_time_zone("Europe/Warsaw")
    entry = await async_setup_voltems(hass, sunsynk_device)
    services = _fake_inverter_services(hass)
    runtime = entry.runtime_data
    ws = await hass_ws_client(hass)
    await _enabled(hass, ws)
    freezer.move_to("2026-12-02 10:10:00+01:00")  # after the login (the token would expire)

    def day(date: Any) -> list[SimpleNamespace]:
        start = dt_util.start_of_local_day(date)
        return [
            SimpleNamespace(
                start=dt_util.as_utc(start + timedelta(hours=h)),
                buy_final_pln_kwh=0.59,
                sell_final_pln_kwh=1.5,
                buy_distribution_pln_kwh=0.15,
                zone=None,
            )
            for h in range(24)
        ]

    monkeypatch.setattr(runtime.prices, "day", day)
    monkeypatch.setattr(ScheduleContext, "sell_floors", lambda *_a, **_k: [1.2] * 24)
    ctx = ScheduleContext(hass, entry, runtime)
    sale = replace(ctx.profiles.sell, tou_soc=20, sell_stop_soc=50, min_sell_price=1.1)
    runtime.schedule.async_set_draft(DaySchedule((sale,) * 24))
    control: ControlService = runtime.control
    work_mode = runtime.coordinator.mapping.fields["work_mode"].entity_id

    async def soc(value: float) -> None:
        hass.states.async_set(SOC, str(value), hass.states.get(SOC).attributes)  # type: ignore[union-attr]
        await runtime.coordinator.async_refresh()

    def mode() -> str:
        state = hass.states.get(work_mode)
        assert state is not None
        return state.state

    await soc(80)
    assert (await call(ws, "control/send"))["result"]["ok"] is True
    selling = mode()
    assert selling == "Allow Export"

    await soc(49)  # the stop is reached within the hour
    await control._tick(dt_util.utcnow())
    normal = mode()
    assert normal != selling
    assert not control.runtime_policy.attempts, "not a repair"

    writes = len(services)
    for value in (52, 49, 53):  # PV lifts the SOC over the stop and back: no flipping
        await soc(value)
        await control._tick(dt_util.utcnow())
    assert len(services) == writes
    assert mode() == normal

    freezer.move_to("2026-12-02 11:00:05+01:00")  # a new hour: the sale may start again
    await control._tick(dt_util.utcnow())
    assert mode() == selling


# ── 20.12 review: switching off, reloads, pauses, mapping, restore ─────────


async def _sent_and_gated(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> tuple[Any, ControlService, list[ServiceCall], asyncio.Event]:
    """Control on and a first send done; then every write waits for the returned gate."""
    entry = await async_setup_voltems(hass, sunsynk_device)
    gate = asyncio.Event()
    gate.set()
    services = _fake_inverter_services(hass, gate=gate)
    ws = await hass_ws_client(hass)
    await _enabled(hass, ws)
    assert (await call(ws, "control/send"))["result"]["ok"] is True
    gate.clear()
    await _night_charge_draft(hass, entry)
    return entry, entry.runtime_data.control, services, gate


async def _until_writing(control: ControlService) -> None:
    for _ in range(100):
        if control.lock.active is not None:
            return
        await asyncio.sleep(0)
    raise AssertionError("the transaction did not start")


@pytest.mark.usefixtures("unlocked")
async def test_switching_off_waits_for_a_running_transaction(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    # Before: control went off at once, the transaction's next writes and its rollback were
    # refused (control_off), the inverter kept a program neither old nor new.
    _entry, control, _services, gate = await _sent_and_gated(hass, hass_ws_client, sunsynk_device)
    send = hass.async_create_task(control.async_send())
    await _until_writing(control)
    disable = hass.async_create_task(control.async_disable(safe_profile=False))
    await asyncio.sleep(0.01)
    assert not disable.done(), "switching off waits for the transaction"
    gate.set()
    result = await send
    await disable
    assert result["tou"] == "committed"
    assert result["ok"] is True
    assert control.enabled is False


@pytest.mark.usefixtures("unlocked")
async def test_switching_off_says_when_the_safe_profile_did_not_go_in(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    entry, _control, _services, gate = await _sent_and_gated(hass, hass_ws_client, sunsynk_device)
    gate.set()
    runtime = entry.runtime_data
    runtime.coordinator.data = replace(runtime.coordinator.data, status=Status.STALE)
    ws = await hass_ws_client(hass)
    off = (await call(ws, "control/disable", safe_profile=True))["result"]
    assert off["enabled"] is False  # the kill switch always works
    assert off["result"] == {"status": "blocked", "blocked": ["data_not_ok"], "ok": False}
    event = runtime.audit.events([EventType.CONTROL_CHANGE])[0]
    assert (event.key, event.params) == ("control_disabled_safe_failed", {"status": "data_not_ok"})


@pytest.mark.usefixtures("unlocked")
async def test_reload_waits_for_a_running_transaction(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    # Every saved setting reloads the entry. Before: the transaction's next write failed
    # (no runtime data) without a rollback, or ran on beside the new service.
    entry, control, _services, gate = await _sent_and_gated(hass, hass_ws_client, sunsynk_device)
    send = hass.async_create_task(control.async_send())
    await _until_writing(control)
    reload = hass.async_create_task(hass.config_entries.async_reload(entry.entry_id))
    await asyncio.sleep(0.01)
    assert not reload.done(), "the reload waits for the transaction"
    gate.set()
    result = await send
    assert await reload
    await hass.async_block_till_done()
    assert result["tou"] == "committed"
    assert entry.runtime_data.control is not control
    assert entry.runtime_data.control.lock is control.lock  # one lock per entry


@pytest.mark.usefixtures("unlocked")
async def test_reload_keeps_pauses_and_the_sale_stop(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    # Before: a reload lifted the pause of a fight with another controller (D-059).
    entry, control, _services, gate = await _sent_and_gated(hass, hass_ws_client, sunsynk_device)
    gate.set()
    control.tou_policy.pause()
    stop = (dt_util.now().replace(minute=0, second=0, microsecond=0), 40)
    control._sell_stopped = {stop}
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    fresh: ControlService = entry.runtime_data.control
    assert fresh.enabled is True  # restored ...
    assert fresh.tou_policy.paused is True  # ... with its pause
    assert fresh._sell_stopped == {stop}


@pytest.mark.usefixtures("unlocked")
async def test_changed_mapping_turns_control_off(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    # The options flow, an import or a restore could point a writable field elsewhere while
    # control ran on.
    entry, _control, _services, gate = await _sent_and_gated(hass, hass_ws_client, sunsynk_device)
    gate.set()
    options = dict(entry.options)
    inverter = dict(options[OPT_INVERTER])
    fields = dict(inverter["fields"])
    fields["export_limit_power"] = {**fields["export_limit_power"], "entity_id": "number.other"}
    options[OPT_INVERTER] = {**inverter, "fields": fields}
    hass.config_entries.async_update_entry(entry, options=options)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    assert runtime.control.enabled is False
    keys = [e.key for e in runtime.audit.events([EventType.CONTROL_CHANGE])]
    assert keys[0] == "control_off_mapping_changed"
    # The new mapping is stored: the next reload restores control as usual.
    await runtime.control.async_unload()
    assert await runtime.control.async_load(runtime.coordinator.mapping) is False  # off now


async def test_restore_keeps_the_sent_schedule(hass: HomeAssistant, sunsynk_device: str) -> None:
    # The applied schedule is the inverter's state: restored from a backup, the 60 s check
    # "repaired" the inverter to that program without a send.
    entry = await async_setup_voltems(hass, sunsynk_device)
    schedule = entry.runtime_data.schedule
    ctx = ScheduleContext(hass, entry, entry.runtime_data)
    program = ToUProgram(tuple(ToUSlot(m, 20, 8000, SlotCharge.NONE) for m in range(0, 1440, 240)))
    sent = AppliedSchedule(ctx.initial_draft(), program, dt_util.utcnow(), "manual")
    await schedule.async_set_applied(sent)
    other = replace(sent, source="auto")
    await schedule.async_restore({"draft": None, "applied": other.to_dict()})
    assert schedule.applied == sent


@pytest.mark.usefixtures("unlocked")
async def test_send_past_the_full_hour_marks_the_hour_it_wrote(
    hass: HomeAssistant,
    sunsynk_device: str,
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # No websocket here: its tokens do not survive the frozen clock. The checks are off: the
    # hourly one would apply 13:00's globals right after the send.
    async def idle(self: ControlService, now: datetime) -> None:
        return None

    monkeypatch.setattr(ControlService, "_run_tick", idle)
    freezer.move_to("2026-11-19 12:59:58+01:00")
    entry = await async_setup_voltems(hass, sunsynk_device)
    gate = asyncio.Event()
    _fake_inverter_services(hass, gate=gate)
    control: ControlService = entry.runtime_data.control
    assert await control.async_enable(restore=True) == []  # only the safety conditions
    await _night_charge_draft(hass, entry)
    send = hass.async_create_task(control.async_send())
    await _until_writing(control)
    freezer.move_to("2026-11-19 13:00:02+01:00")
    gate.set()
    assert (await send)["ok"] is True
    # The globals written were 12:00's: the 13:00 ones are still due.
    assert control._applied_hour == datetime.fromisoformat("2026-11-19 12:00:00+01:00")


async def test_repeated_autumn_hour_uses_its_own_sell_price(
    hass: HomeAssistant,
    sunsynk_device: str,
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 17.12 review: the daily price list keeps the first 02:00 of 25.10; the second 02:00
    # (UTC+1) sold at the first one's price.
    await hass.config.async_set_time_zone("Europe/Warsaw")
    freezer.move_to("2026-10-25 01:30:00+00:00")  # 02:30 UTC+1, the repeated hour
    entry = await async_setup_voltems(hass, sunsynk_device)
    runtime = entry.runtime_data
    ctx = ScheduleContext(hass, entry, runtime)
    hours = list(ctx.initial_draft().hours)
    hours[2] = ctx.profiles.sell
    runtime.schedule.async_set_draft(DaySchedule(tuple(hours)))
    monkeypatch.setattr(ScheduleContext, "prices_today", lambda _self: [(None, 2.0)] * 24)
    monkeypatch.setattr(
        runtime.prices, "at", lambda _moment: SimpleNamespace(sell_final_pln_kwh=0.0)
    )
    target = runtime.control.target(TargetKind.SEND)
    assert target.state is not None
    assert target.state.sell_price == 0.0


async def test_auto_sale_needs_the_current_plan_to_sell_too(
    hass: HomeAssistant, sunsynk_device: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 17.12 / 20.12 review: the sent AUTO program is a daily template, so today's sale replays
    # tomorrow unless a newer plan is sent first; the DP may not want it then.
    await hass.config.async_set_time_zone("Europe/Warsaw")
    entry = await async_setup_voltems(hass, sunsynk_device)
    runtime = entry.runtime_data
    control: ControlService = runtime.control

    def day(date: Any) -> list[SimpleNamespace]:
        start = dt_util.start_of_local_day(date)
        return [
            SimpleNamespace(
                start=dt_util.as_utc(start + timedelta(hours=h)),
                buy_final_pln_kwh=0.59,
                sell_final_pln_kwh=1.5,
                buy_distribution_pln_kwh=0.15,
                zone=None,
            )
            for h in range(24)
        ]

    monkeypatch.setattr(runtime.prices, "day", day)
    ctx = ScheduleContext(hass, entry, runtime)
    sale = replace(ctx.profiles.sell, tou_soc=20, sell_stop_soc=None, min_sell_price=0.0)
    selling = DaySchedule((sale,) * 24)
    program = ToUProgram(tuple(ToUSlot(m, 20, 8000, SlotCharge.NONE) for m in range(0, 1440, 240)))
    await runtime.schedule.async_set_applied(
        AppliedSchedule(selling, program, dt_util.utcnow(), "auto")
    )
    runtime.auto.schedule = DaySchedule((ctx.profiles.normal,) * 24)  # today's plan: no sale
    runtime.auto.valid_at = dt_util.utcnow()
    target = control.target(TargetKind.ACTIVE)
    assert target.state is not None
    assert target.state.work_mode is not WorkMode.SELLING_FIRST
    assert target.sale_vetoed

    runtime.auto.schedule = selling  # the current plan sells too
    assert control.target(TargetKind.ACTIVE).state.work_mode is WorkMode.SELLING_FIRST  # type: ignore[union-attr]
    runtime.auto.valid_at = dt_util.utcnow() - timedelta(hours=2)  # ... but is not current
    assert control.target(TargetKind.ACTIVE).sale_vetoed


@pytest.mark.usefixtures("unlocked")
async def test_execution_view_says_what_the_inverter_runs(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    # docs/12 pt 1: the switch alone let the panel read "AUTO controls" before anything was sent.
    entry = await async_setup_voltems(hass, sunsynk_device)
    _fake_inverter_services(hass)
    runtime = entry.runtime_data
    control: ControlService = runtime.control
    assert control.execution_view()["state"] == "off"
    ws = await hass_ws_client(hass)
    await _enabled(hass, ws)
    view = control.execution_view()
    assert (view["state"], view["last_send_at"]) == ("not_armed", None)
    assert (await call(ws, "control/send"))["result"]["ok"] is True
    view = control.execution_view()
    assert (view["state"], view["last_send_ok"], view["applied_source"]) == (
        "active",
        True,
        "manual",
    )
    assert view["read_at"] is not None
    good = runtime.coordinator.data
    runtime.coordinator.data = replace(good, status=Status.STALE)
    assert control.execution_view()["held"] == ["data_not_ok"]
    runtime.coordinator.data = good
    assert build_payload(runtime)["execution"]["state"] == "active"  # in the panel's snapshot
