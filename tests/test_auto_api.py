"""AUTO (shadow mode) on a fake HA: planning, reasons, instruction, hysteresis, failures."""

from __future__ import annotations

from datetime import date, datetime, timedelta, tzinfo
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant.common import async_fire_time_changed
from pytest_homeassistant.typing import WebSocketGenerator

from custom_components.voltems import auto_plan, auto_service
from custom_components.voltems.audit.model import EventType
from custom_components.voltems.planner.inputs import HourData
from custom_components.voltems.schedule_view import ScheduleInputs

from .conftest import async_setup_voltems


def fake_collect(inputs: ScheduleInputs) -> Any:
    now, tz = inputs.now, inputs.tz
    start = now.replace(minute=0, second=0, microsecond=0)
    hours = {}
    for i in range(-2, 50):
        t = start + timedelta(hours=i)
        local = t.astimezone(tz)
        hours[t] = HourData(
            buy=0.5858 if i < 8 else 1.1937,  # cheap now, expensive later: charge now
            sell=2.0 if local.hour in (18, 19) else 0.5,
            pv_p10=0.1,
            pv_p50=0.2 if 9 <= local.hour < 15 else 0.0,
            load=1.0,
        )
    return hours, []


async def call(ws: Any, type_: str, **data: Any) -> dict[str, Any]:
    await ws.send_json_auto_id({"type": f"voltems/{type_}", **data})
    response: dict[str, Any] = await ws.receive_json()
    return response


@pytest.fixture
def collect(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(auto_plan, "collect_hours", fake_collect)


# 15 minutes later must stay in the same hour: the plan charges in its first hour and the fixture
# SOC does not move, so crossing the hour would rightly be a SOC drift. A fixed time early in the
# hour (moving the clock after the fixtures made their states stale, D-087).
EARLY_IN_THE_HOUR = "2026-11-09 10:01:00"


@pytest.mark.freeze_time(EARLY_IN_THE_HOUR)
async def test_auto_plans_in_shadow_mode(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
    collect: None,
    freezer: FrozenDateTimeFactory,
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)
    ws = await hass_ws_client(hass)
    response = await call(ws, "auto/mode", mode="auto")
    assert response["success"] is True
    await hass.async_block_till_done()

    view = (await call(ws, "auto/get"))["result"]
    assert view["mode"] == "auto"
    assert view["error"] is None
    plan = view["plan"]
    assert plan["strategy"] == "max_profit"
    assert plan["reason"] == "first"
    actions = {h["action"] for h in plan["hours"]}
    # Cheap now, 2.00 zl at 18-19: charge from the grid now and sell the battery's own energy in
    # the evening; one plan does both (D-085).
    assert "battery_sell" in actions
    assert all(h["reason"] for h in plan["hours"])
    # The SOC the inverter follows under the fitted six programs, next to the plan's (D-152).
    first = plan["hours"][0]
    assert first["fitted_soc_start"] == pytest.approx(first["soc_start"], abs=0.1)
    assert all("fitted_soc_end" in h for h in plan["hours"])
    # What AUTO gains against plain self-use, over a stated range (20.12 review): here it
    # charges cheap and sells at 2.00 zl, so the same model gives it a positive gain.
    assert plan["horizon_end"] > plan["hours"][-1]["start"]
    assert plan["vs_baseline_pln"] == pytest.approx(
        plan["baseline_cost"] - plan["fitted_cost"], abs=0.011
    )
    assert plan["vs_baseline_pln"] > 0
    schedule = view["schedule"]
    assert schedule["validation"]["ok"] is True
    assert schedule["instruction"]["slots"]
    # Control is off: nothing written, but the would-be write is logged.
    assert hass.states.get("switch.voltems_control").state == "off"  # type: ignore[union-attr]
    audit = entry.runtime_data.audit
    assert audit.events([EventType.PLAN])
    assert audit.events([EventType.SHADOW_WRITE])

    # Same inputs 15 minutes later: hysteresis keeps the adopted plan, even though the
    # battery voltage (and so the kW limits) changed: it is not a settings change (D-077).
    freezer.tick(timedelta(minutes=14, seconds=50))
    for entity_id, value in (
        ("sensor.deye_battery_voltage", "52.317"),
        ("sensor.deye_battery_power", None),  # heartbeat: the readings stay fresh
    ):
        state = hass.states.get(entity_id)
        assert state is not None
        hass.states.async_set(entity_id, value or state.state, state.attributes, force_update=True)
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=10))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    view = (await call(ws, "auto/get"))["result"]
    assert view["error"] is None
    assert view["checked_at"] != plan["created"]  # replanned...
    assert len(audit.events([EventType.PLAN])) == 1  # ...and kept the adopted plan

    # The AUTO schedule can be marked as set by hand like a manual draft.
    marked = await call(ws, "schedule/mark_applied", source="auto")
    assert marked["success"] is True


@pytest.mark.freeze_time(EARLY_IN_THE_HOUR)
async def test_energy_left_is_valued_by_the_days_after_the_horizon(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
    collect: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # D-153: the horizon ends with 10.11; 11.11 (a holiday, wholly off-peak in G12w) and the
    # weekdays 12.11 and 13.11 value the energy left, hour by hour, from the tariff.
    seen: list[auto_plan.Prepared] = []

    def spy(*args: Any, **kwargs: Any) -> auto_plan.Prepared:
        prepared = auto_plan.prepare(*args, **kwargs)
        seen.append(prepared)
        return prepared

    monkeypatch.setattr(auto_service, "prepare", spy)
    await async_setup_voltems(hass, sunsynk_device)
    ws = await hass_ws_client(hass)
    assert (await call(ws, "auto/mode", mode="auto"))["success"] is True
    await hass.async_block_till_done()
    assert seen
    buys = seen[-1].next_buys
    assert len(buys) == 72
    assert all(b is not None for b in buys)
    assert len(set(buys[:24])) == 1  # the holiday: one zone
    assert buys[24:48] == buys[48:]  # two weekdays alike
    assert len(set(buys[24:])) == 2  # off-peak and peak


@pytest.mark.freeze_time(EARLY_IN_THE_HOUR)
async def test_a_moderate_soc_drift_keeps_a_plan_that_is_still_good(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
    collect: None,
) -> None:
    # D-140: every drift over 5 pp used to adopt (and send) a new plan: on 5.12 (a flat
    # weekend price) 12 drift sends wrote 92 fields for nothing. Now the money decides, unless
    # the drift is large.
    entry = await async_setup_voltems(hass, sunsynk_device)
    ws = await hass_ws_client(hass)
    await call(ws, "auto/mode", mode="auto")
    await hass.async_block_till_done()
    auto = entry.runtime_data.auto
    audit = entry.runtime_data.audit

    def adopted() -> list[str]:
        events = audit.events([EventType.PLAN])
        return [e.params["reason"] for e in events if e.key == "auto_plan_adopted"]

    assert adopted() == ["first"]
    hour = next(iter(auto._expected_soc))
    soc = auto._expected_soc[hour]

    auto._expected_soc[hour] = soc + 8  # moderate: the same inputs, nothing to gain
    await auto._async_run()
    assert adopted() == ["first"]

    auto._expected_soc[hour] = soc + 25  # large: replaced whatever the money says
    await auto._async_run()
    assert adopted() == ["soc_drift", "first"]


@pytest.mark.freeze_time(EARLY_IN_THE_HOUR)
async def test_a_plan_reaching_further_renews_one_that_would_run_out(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
    collect: None,
) -> None:
    # D-149: without a gain over the hysteresis the adopted plan was kept for days, past its
    # horizon: no plan hours for the history and no expected SOC for the drift check.
    entry = await async_setup_voltems(hass, sunsynk_device)
    ws = await hass_ws_client(hass)
    await call(ws, "auto/mode", mode="auto")
    await hass.async_block_till_done()
    auto = entry.runtime_data.auto
    audit = entry.runtime_data.audit

    def adopted() -> list[str]:
        events = audit.events([EventType.PLAN])
        return [e.params["reason"] for e in events if e.key == "auto_plan_adopted"]

    await auto._async_run()
    assert adopted() == ["first"]  # the same horizon: kept

    hours = sorted(auto._expected_soc)
    for key in hours[len(hours) // 2 :]:
        del auto._expected_soc[key]  # the adopted plan ends earlier than a new one would
    await auto._async_run()
    assert adopted() == ["horizon", "first"]
    assert sorted(auto._expected_soc) == hours  # renewed over the whole horizon
    assert (await call(ws, "auto/get"))["result"]["plan"]["reason"] == "horizon"


STORM = "input_boolean.storm_alert"


async def test_storm_reserve_raises_every_hour_while_the_alert_is_on(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
    collect: None,
    freezer: FrozenDateTimeFactory,
) -> None:
    # D-146: an on/off alert keeps the storm reserve in every hour; its change replans at once.
    hass.states.async_set(STORM, "off", {"friendly_name": "Ostrzeżenie burzowe"})
    hass.states.async_set("binary_sensor.door", "off", {"friendly_name": "Drzwi"})
    entry = await async_setup_voltems(hass, sunsynk_device)
    ws = await hass_ws_client(hass)
    await call(ws, "auto/mode", mode="auto")
    candidates = (await call(ws, "auto/storm_candidates"))["result"]["candidates"]
    assert candidates[0] == {"entity_id": STORM, "name": "Ostrzeżenie burzowe", "suggested": True}
    door = next(c for c in candidates if c["entity_id"] == "binary_sensor.door")
    assert door["suggested"] is False
    # VoltEMS's own on/off entities follow the plan: never offered, never accepted.
    own = "binary_sensor.voltems_tou_in_sync"
    assert hass.states.get(own) is not None
    assert own not in {c["entity_id"] for c in candidates}
    assert (await call(ws, "auto/settings", storm_entity=own))["success"] is False
    bad = await call(ws, "auto/settings", storm_entity="sensor.deye_battery_soc")
    assert bad["success"] is False
    saved = await call(ws, "auto/settings", storm_entity=STORM, storm_reserve_soc=70)
    assert saved["result"]["storm_active"] is False
    freezer.tick(timedelta(seconds=11))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    auto = entry.runtime_data.auto
    audit = entry.runtime_data.audit

    def adopted() -> list[str]:
        events = audit.events([EventType.PLAN])
        return [e.params["reason"] for e in events if e.key == "auto_plan_adopted"]

    before = adopted()
    hass.states.async_set(STORM, "on", {"friendly_name": "Ostrzeżenie burzowe"})
    freezer.tick(timedelta(seconds=11))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert adopted() == ["storm_reserve", *before]
    assert auto.storm_active()
    plan = auto.snapshot
    assert plan is not None
    assert "storm_reserve" in plan["notes"]
    assert all(h["reserve_soc"] >= 70 for h in plan["hours"])

    hass.states.async_set(STORM, "off", {"friendly_name": "Ostrzeżenie burzowe"})
    freezer.tick(timedelta(seconds=11))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert adopted()[0] == "storm_reserve"  # the end of the alert is a storm change too
    assert not any(h["reserve_soc"] for h in (auto.snapshot or {}).get("hours", []))


async def test_settings_and_arbitrage_consent_are_logged(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
    collect: None,
    freezer: FrozenDateTimeFactory,
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)
    ws = await hass_ws_client(hass)
    await call(ws, "auto/mode", mode="auto")
    response = await call(ws, "auto/settings", strategy="balanced", arbitrage="single")
    assert response["success"] is True
    freezer.tick(timedelta(seconds=11))  # replans are debounced (10 s)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert entry.options["auto"] == {
        "strategy": "balanced",
        "arbitrage": "single",
        "hysteresis_pln": 0.2,
        "reserve_enabled": False,
        "reserve_soc": 50,
        "reserve_ready_hour": 0,
        "storm_entity": None,
        "storm_reserve_soc": 50,
        "sell_threshold": False,
        "full_enabled": False,
        "full_days": 10,
        "full_hours": 3,
    }
    (consent,) = entry.runtime_data.audit.events([EventType.CONFIG_CHANGE])
    assert consent.key == "arbitrage_changed"
    assert consent.params == {"mode": "single"}
    plan = (await call(ws, "auto/get"))["result"]["plan"]
    assert plan["reason"] == "settings"
    assert "battery_sell" not in {h["action"] for h in plan["hours"]}  # balanced never sells
    bad = await call(ws, "auto/settings", strategy="yolo")
    assert bad["success"] is False
    legacy = await call(ws, "auto/settings", arbitrage=True)  # the pre-D-088 switch
    assert legacy["success"] is False


@pytest.mark.usefixtures("collect")
@pytest.mark.freeze_time(EARLY_IN_THE_HOUR)
async def test_plan_that_would_sell_grid_energy_is_replaced(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Same hour (no SOC drift), same prices: only the grid energy in the battery changes.
    grid = {"kwh": 0.0}

    async def history(
        _self: auto_service.AutoService,
        _now: datetime,
        _tz: tzinfo,
        soc: float | None,
        capacity_kwh: float,
    ) -> tuple[float, int]:
        return min(grid["kwh"], capacity_kwh * (soc or 0) / 100), 0

    monkeypatch.setattr(auto_service.AutoService, "_async_history", history)
    entry = await async_setup_voltems(hass, sunsynk_device)
    ws = await hass_ws_client(hass)
    await call(ws, "auto/mode", mode="auto")
    await hass.async_block_till_done()
    view = (await call(ws, "auto/get"))["result"]
    assert view["plan"]["reason"] == "first"
    assert "battery_sell" in {h["action"] for h in view["plan"]["hours"]}
    assert isinstance(view["duration_ms"], int)
    assert set(view["timing"]) == {"history_ms", "plan_ms", "fit_ms"}  # D-103

    # The statistics now show that the battery holds grid energy only (e.g. a grid charge seen
    # with a delay): the adopted schedule would sell it, the hysteresis must not keep it (D-087).
    grid["kwh"] = 1e6
    freezer.tick(timedelta(minutes=14, seconds=50))
    state = hass.states.get("sensor.deye_battery_power")
    assert state is not None
    hass.states.async_set(state.entity_id, state.state, state.attributes, force_update=True)
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=10))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    view = (await call(ws, "auto/get"))["result"]
    assert view["plan"]["reason"] == "grid_sale"
    adopted = entry.runtime_data.audit.events([EventType.PLAN])
    assert [e.params["reason"] for e in adopted] == ["grid_sale", "first"]
    assert "duration_ms" in adopted[0].details


async def test_missing_prices_mean_no_plan(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
    freezer: FrozenDateTimeFactory,
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)  # no tariff: BUY unknown
    ws = await hass_ws_client(hass)
    await call(ws, "auto/mode", mode="auto")
    await hass.async_block_till_done()
    view = (await call(ws, "auto/get"))["result"]
    assert view["plan"] is None
    assert view["error"] in {"no_prices", "no_consumption"}

    # Right after a restart or reload data is still loading: nothing logged nor notified yet.
    audit = entry.runtime_data.audit

    def failures() -> list[str]:
        events = audit.events([EventType.DATA_ISSUE])
        return [e.params["code"] for e in events if e.key == "auto_plan_failed"]

    freezer.tick(timedelta(minutes=9))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert failures() == []

    # The failure lasts 10 minutes: logged once (the notification follows the log).
    # The current cause is reported (the fixture states also go stale by then).
    freezer.tick(timedelta(minutes=1, seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    (code,) = failures()
    assert code in {"no_prices", "no_consumption", "soc_unknown"}

    # Later runs repeat no cause already reported (a new cause is logged at once).
    for _ in range(4):
        freezer.tick(timedelta(minutes=15))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    codes = failures()
    assert len(codes) == len(set(codes))


@pytest.mark.freeze_time(EARLY_IN_THE_HOUR)
async def test_unreadable_inverter_values_mean_no_plan_without_saved_profiles(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
    collect: None,
) -> None:
    # A plan made with the entity maxima could be sent once the value reads again.
    await async_setup_voltems(hass, sunsynk_device)
    hass.states.async_set("number.deye_battery_max_charge_current", "unavailable")
    await hass.async_block_till_done()
    ws = await hass_ws_client(hass)
    await call(ws, "auto/mode", mode="auto")
    await hass.async_block_till_done()
    view = (await call(ws, "auto/get"))["result"]
    assert view["plan"] is None
    assert view["error"] == "profiles_unreadable"


async def test_failure_gone_by_the_end_of_the_grace_is_not_logged(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
    collect: None,
    freezer: FrozenDateTimeFactory,
) -> None:
    # Live 6.11: after a restart AUTO ran at 20:15:00, the inverter data came at 20:15:03.
    # The grace timer must replan instead of reporting the remembered soc_unknown.
    entry = await async_setup_voltems(hass, sunsynk_device)
    soc = hass.states.get("sensor.deye_battery_soc")
    assert soc is not None
    hass.states.async_set(soc.entity_id, "unavailable", soc.attributes)
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=3))  # coordinator throttle
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    ws = await hass_ws_client(hass)
    await call(ws, "auto/mode", mode="auto")
    await hass.async_block_till_done()
    assert (await call(ws, "auto/get"))["result"]["error"] == "soc_unknown"

    # Data back after a few minutes; no other trigger before the grace ends.
    freezer.tick(timedelta(minutes=9, seconds=50))
    for entity_id, value in ((soc.entity_id, soc.state), ("sensor.deye_battery_power", None)):
        state = hass.states.get(entity_id)
        assert state is not None
        hass.states.async_set(
            entity_id,
            value or state.state,
            soc.attributes if value else state.attributes,
            force_update=True,
        )
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=12))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    view = (await call(ws, "auto/get"))["result"]
    assert view["error"] is None
    assert view["plan"] is not None
    events = entry.runtime_data.audit.events([EventType.DATA_ISSUE])
    assert [e for e in events if e.key == "auto_plan_failed"] == []


async def test_replans_as_soon_as_inverter_data_returns(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
    collect: None,
    freezer: FrozenDateTimeFactory,
) -> None:
    await async_setup_voltems(hass, sunsynk_device)
    soc = hass.states.get("sensor.deye_battery_soc")
    assert soc is not None
    hass.states.async_set(soc.entity_id, "unavailable", soc.attributes)
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=3))  # coordinator throttle
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    ws = await hass_ws_client(hass)
    await call(ws, "auto/mode", mode="auto")
    await hass.async_block_till_done()
    assert (await call(ws, "auto/get"))["result"]["error"] == "soc_unknown"

    # A minute later the add-on publishes again: no need to wait for the tick or the grace.
    freezer.tick(timedelta(minutes=1))
    hass.states.async_set(soc.entity_id, soc.state, soc.attributes, force_update=True)
    power = hass.states.get("sensor.deye_battery_power")
    assert power is not None
    hass.states.async_set(power.entity_id, power.state, power.attributes, force_update=True)
    await hass.async_block_till_done()
    for _ in range(3):  # coordinator throttle (2 s) + AUTO debounce (10 s)
        freezer.tick(timedelta(seconds=5))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    view = (await call(ws, "auto/get"))["result"]
    assert view["error"] is None
    assert view["plan"] is not None


async def test_cheap_days_come_from_the_tariff_zones(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    # The fixture tariff is Enea G12w: weekends and holidays are wholly off-peak (D-086).
    entry = await async_setup_voltems(hass, sunsynk_device)
    auto = entry.runtime_data.auto
    friday, saturday, holiday = date(2026, 11, 13), date(2026, 11, 14), date(2026, 11, 11)
    assert auto.cheap_days({friday, saturday, holiday}) == {saturday, holiday}
    ws = await hass_ws_client(hass)
    view = (await call(ws, "auto/get"))["result"]
    assert view["reserve_available"] is True
    stored = await call(
        ws, "auto/settings", reserve_enabled=True, reserve_soc=60, reserve_ready_hour=9
    )
    assert stored["success"] is True
    assert stored["result"]["settings"]["reserve_soc"] == 60
    bad = await call(ws, "auto/settings", reserve_ready_hour=20)
    assert bad["success"] is False


@pytest.mark.usefixtures("collect")
@pytest.mark.freeze_time(EARLY_IN_THE_HOUR)
async def test_history_shows_the_plan_of_the_running_hour(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    await async_setup_voltems(hass, sunsynk_device)
    ws = await hass_ws_client(hass)
    await call(ws, "auto/mode", mode="auto")
    await hass.async_block_till_done()
    result = (await call(ws, "auto/history"))["result"]
    assert result["date"] == "2026-11-09"
    assert result["next"] is None
    assert len(result["hours"]) == 24
    running = next(h for h in result["hours"] if h["start"] == "2026-11-09T10:00:00+00:00")
    assert running["planned"]["action"]
    assert running["soc_actual"] is not None
    old = await call(ws, "auto/history", date="2026-10-01")
    assert old["error"]["code"] == "invalid_date"


@pytest.mark.usefixtures("collect")
@pytest.mark.freeze_time(EARLY_IN_THE_HOUR)
async def test_review_lists_seven_days_from_own_records(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    await async_setup_voltems(hass, sunsynk_device)
    ws = await hass_ws_client(hass)
    await call(ws, "auto/mode", mode="auto")
    await hass.async_block_till_done()
    review = (await call(ws, "auto/review"))["result"]
    days = review["days"]
    assert [d["date"] for d in days[:2]] == ["2026-11-09", "2026-11-08"]
    assert len(days) == 7
    assert days[0]["plans"] == {"first": 1}
    assert days[0]["planned"]["hours"] == 1  # the running hour is recorded
    assert "dem" not in str(review).lower()


@pytest.mark.freeze_time(EARLY_IN_THE_HOUR)
async def test_preview_in_manual_adopts_and_logs_nothing(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
    collect: None,
) -> None:
    """D-125: the AUTO plan as a preview in Manual, compared with the draft's estimate."""
    entry = await async_setup_voltems(hass, sunsynk_device)
    ws = await hass_ws_client(hass)
    response = await call(ws, "auto/preview")
    assert response["success"] is True
    preview = response["result"]
    assert preview["status"] == "ok"
    assert preview["strategy"] == "max_profit"
    assert len(preview["schedule"]) == 24
    assert {h["mode"] for h in preview["schedule"]} & {"charge", "sell"}
    assert 1 <= preview["range_count"] <= 6
    assert "estimate" in preview  # None without a SOC reading, else the draft's model
    assert preview["hysteresis_pln"] == pytest.approx(0.2)
    assert len(preview["plan_hours"]) == 24
    assert {"action", "soc_start", "soc_end", "reason"} <= set(preview["plan_hours"][0])
    assert preview["merges"] >= 0

    runtime = entry.runtime_data
    assert runtime.auto.mode == "manual"
    assert runtime.auto.schedule is None  # nothing adopted
    assert runtime.auto.error is None
    assert not runtime.auto.history.hours  # no plan history
    assert not runtime.audit.events([EventType.PLAN, EventType.SHADOW_WRITE, EventType.DATA_ISSUE])

    again = (await call(ws, "auto/preview"))["result"]
    assert again["computed_at"] == preview["computed_at"]  # cached within the TTL


@pytest.mark.freeze_time(EARLY_IN_THE_HOUR)
async def test_preview_is_not_offered_in_auto(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
    collect: None,
) -> None:
    await async_setup_voltems(hass, sunsynk_device)
    ws = await hass_ws_client(hass)
    await call(ws, "auto/mode", mode="auto")
    await hass.async_block_till_done()
    assert (await call(ws, "auto/preview"))["result"] == {"status": "auto"}


@pytest.mark.freeze_time(EARLY_IN_THE_HOUR)
async def test_preview_error_is_not_cached(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
    collect: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A missing SOC right after a restart must not stick for the cache time (18.11)."""
    entry = await async_setup_voltems(hass, sunsynk_device)
    ws = await hass_ws_client(hass)
    service = entry.runtime_data.auto
    real = service._async_compute
    failing = True

    async def compute(now: datetime) -> Any:
        return ("soc_unknown", "") if failing else await real(now)

    monkeypatch.setattr(service, "_async_compute", compute)
    assert (await call(ws, "auto/preview"))["result"]["error"] == "soc_unknown"
    failing = False
    assert (await call(ws, "auto/preview"))["result"]["status"] == "ok"
