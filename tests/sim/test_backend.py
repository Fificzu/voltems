"""Simulator backend: PV and consumption models, the bar's validation, command errors (D-148)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from custom_components.voltems.data.solcast import Estimate
from custom_components.voltems.data.tariffs import load_catalog
from sim.voltems_sim import load, pv
from sim.voltems_sim.config import ConfigError, SimConfig, derive
from sim.voltems_sim.dispatch import Dispatcher, SimError, Unhandled
from sim.voltems_sim.engine import Engine, SimData
from sim.voltems_sim.presets import HOUSES, INVERTERS
from sim.voltems_sim.replay import WEEK_START_SOC

WARSAW = ZoneInfo("Europe/Warsaw")


# ── PV ──────────────────────────────────────────────────────────────────


def meteo(gti: dict[str, list[float | None]], temps: list[float] | None = None) -> dict[str, Any]:
    times = ["2026-06-15T10:00", "2026-06-15T11:00", "2026-06-15T12:00"]
    hourly: dict[str, list[Any]] = {"time": times}
    for model, values in gti.items():
        hourly[f"global_tilted_irradiance_{model}"] = values
        hourly[f"temperature_2m_{model}"] = temps or [20.0, 20.0, 20.0]
    return {"hourly": hourly}


def test_open_meteo_hours_shift_back_and_models_give_the_band() -> None:
    payload = meteo({"a": [500, 800, None], "b": [400, 600, None], "c": [600, 700, None]})
    out = pv.from_open_meteo(payload, kwp=10)
    # The value stamped 11:00 is the mean of 10:00-11:00.
    start = datetime(2026, 6, 15, 9, tzinfo=UTC)
    assert set(out) == {start, start + timedelta(hours=1)}  # no value at 12:00: unknown
    first = out[start]
    assert first.p10 < first.p50 < first.p90
    assert first.p50 == pytest.approx(pv.kwh(500, 10, 20.0), abs=1e-3)


def test_single_model_gets_a_fixed_band() -> None:
    out = pv.from_open_meteo(meteo({"a": [500, 0, None]}), kwp=8)
    first = next(iter(out.values()))
    assert first.p10 == pytest.approx(first.p50 * pv.BAND[0], abs=1e-3)
    assert pv.from_open_meteo({"hourly": {}}, kwp=8) == {}


def test_heat_lowers_the_yield() -> None:
    assert pv.kwh(800, 10, 35.0) < pv.kwh(800, 10, 5.0)
    assert pv.kwh(0, 10, 20.0) == 0.0


def test_clear_sky_follows_the_sun_and_the_weather() -> None:
    day = [datetime(2026, 6, 21, h, tzinfo=UTC) for h in range(24)]

    def sky(azimuth: float, weather: str) -> dict[datetime, Estimate]:
        return pv.clear_sky(
            day, latitude=52.2, longitude=21.0, tilt=35, azimuth=azimuth, kwp=10.0, weather=weather
        )

    south = sky(0, "sunny")
    cloudy = sky(0, "cloudy")
    assert south[day[0]].p50 == 0  # 2:00 local: night
    assert south[day[10]].p50 > 6  # noon in June: near peak
    assert sum(e.p50 for e in cloudy.values()) < 0.3 * sum(e.p50 for e in south.values())
    east = sky(-90, "sunny")
    assert east[day[5]].p50 > south[day[5]].p50  # 7:00 local: east panels lead


# ── consumption ─────────────────────────────────────────────────────────


def day_total(day: date, profile: str, *addons: str, annual: float = 3000) -> float:
    loads = load.day_loads(
        day, WARSAW, annual_kwh=annual, profile=profile, addons=frozenset(addons)
    )
    return sum(loads.values())


def test_yearly_total_matches_the_setting() -> None:
    days = [date(2026, 1, 1) + timedelta(days=i) for i in range(365)]
    assert sum(day_total(d, "evening", annual=3650) for d in days) == pytest.approx(3650, rel=0.02)


def test_dst_day_has_25_hours_and_add_ons_add_up() -> None:
    day = date(2026, 10, 25)
    base = load.day_loads(day, WARSAW, annual_kwh=3000, profile="flat", addons=frozenset())
    assert len(base) == 25
    extra = day_total(day, "flat", "ev_night") - day_total(day, "flat")
    assert extra == pytest.approx(load.EV_KWH, abs=0.01)


def test_heat_pump_runs_in_winter_only() -> None:
    winter, summer = date(2026, 1, 15), date(2026, 7, 15)
    assert day_total(winter, "evening", "heat_pump") - day_total(winter, "evening") > 15
    assert day_total(summer, "evening", "heat_pump") == pytest.approx(day_total(summer, "evening"))


def test_remote_work_only_on_working_days() -> None:
    monday, sunday = date(2026, 12, 7), date(2026, 12, 6)
    assert day_total(monday, "day", "remote_work") > day_total(monday, "day")
    assert day_total(sunday, "day", "remote_work") == pytest.approx(day_total(sunday, "day"))


# ── the bar ─────────────────────────────────────────────────────────────


def test_every_preset_derives_valid_settings() -> None:
    catalog = load_catalog()
    for house in HOUSES:
        config = SimConfig.from_dict({"house": house.id})
        derived = derive(config, catalog)
        assert derived.battery.capacity_kwh == house.battery_kwh
        assert derived.selection.osd == house.osd
    assert {i.phases for i in INVERTERS} == {1, 3}


def test_bar_values_are_checked() -> None:
    assert SimConfig.from_dict({"house": "small_home", "pv_kwp": 6.5}).pv_kwp == 6.5
    for bad in ({"pv_kwp": -1}, {"latitude": 40}, {"addons": ["jacuzzi"]}, {"weather": "rain"}):
        with pytest.raises(ConfigError):
            SimConfig.from_dict(bad)
    with pytest.raises(ConfigError) as err:
        derive(SimConfig(osd="enea", product="pge_obrot/pge_g11_2026"), load_catalog())
    assert err.value.field == "product"


# ── commands ────────────────────────────────────────────────────────────


@pytest.fixture
def dispatcher() -> Dispatcher:
    now = datetime(2026, 12, 9, 12, 30, tzinfo=WARSAW)
    return Dispatcher(Engine(SimConfig(weather="variable"), SimData(), now))


def test_the_battery_starts_the_week_where_the_bar_says(dispatcher: Dispatcher) -> None:
    engine = dispatcher.engine
    engine.configure(now=datetime(2026, 12, 2, 0, 0, tzinfo=WARSAW))  # a week before today
    assert engine.week().start == datetime(2026, 12, 2, 0, 0, tzinfo=WARSAW)
    assert engine.live().soc == pytest.approx(WEEK_START_SOC)


def test_command_errors_use_the_integration_codes(dispatcher: Dispatcher) -> None:
    cases: list[tuple[dict[str, Any], str]] = [
        ({"type": "voltems/schedule/save", "hours": "nope"}, "invalid_format"),
        ({"type": "voltems/schedule/save", "hours": [{}] * 24}, "invalid_schedule"),
        ({"type": "voltems/schedule/reset", "source": "inverter"}, "tou_unreadable"),
        (
            {"type": "voltems/auto/settings", "storm_entity": "binary_sensor.x"},
            "invalid_storm_entity",
        ),
        ({"type": "voltems/auto/settings", "hysteresis_pln": 500}, "invalid_format"),
    ]
    for msg, code in cases:
        with pytest.raises(SimError) as err:
            dispatcher.handle(msg)
        assert err.value.code == code
    with pytest.raises(Unhandled):
        dispatcher.handle({"type": "voltems/control/send"})


def test_manual_mode_previews_auto(dispatcher: Dispatcher) -> None:
    assert dispatcher.handle({"type": "voltems/auto/preview"}) == {"status": "auto"}
    view = dispatcher.handle({"type": "voltems/auto/mode", "mode": "manual"})
    assert view["mode"] == "manual"
    preview = dispatcher.handle({"type": "voltems/auto/preview"})
    assert preview["status"] == "ok"
    assert preview["range_count"] <= 6


def test_settings_change_replans(dispatcher: Dispatcher) -> None:
    before = dispatcher.handle({"type": "voltems/auto/get"})["revision"]
    view = dispatcher.handle({"type": "voltems/auto/settings", "strategy": "balanced"})
    assert view["settings"]["strategy"] == "balanced"
    assert view["revision"] > before
    assert all(h["action"] != "battery_sell" for h in view["plan"]["hours"])  # never sells


def test_full_charge_shows_in_the_plan(dispatcher: Dispatcher) -> None:
    dispatcher.handle({"type": "voltems/auto/mode", "mode": "auto"})
    assert dispatcher.handle({"type": "voltems/auto/get"})["plan"]["full_window"] is None
    message = {"type": "voltems/auto/settings", "full_enabled": True, "full_hours": 4}
    view = dispatcher.handle(message)
    assert view["settings"]["full_hours"] == 4
    begin, end = (datetime.fromisoformat(t) for t in view["plan"]["full_window"])
    assert end - begin == timedelta(hours=4)
    assert "full_charge" in view["plan"]["notes"]


def test_marked_schedule_is_shown_as_applied(dispatcher: Dispatcher) -> None:
    view = dispatcher.handle({"type": "voltems/schedule/mark_applied"})
    assert view["applied"]["matches_draft"] is True
    assert view["sync_status"] == "in_sync"


def test_panel_battery_form_changes_the_simulation(dispatcher: Dispatcher) -> None:
    engine = dispatcher.engine
    form = {**engine.battery_settings().to_dict(), "capacity_kwh": 22.5, "reserve_soc": 30}
    saved = dispatcher.handle({"type": "voltems/settings/battery", "battery": form})
    assert saved == {"saved": True, "errors": {}}
    assert (engine.config.battery_kwh, engine.config.reserve_soc) == (22.5, 30)
    view = dispatcher.handle({"type": "voltems/settings/get"})
    assert view["battery"]["capacity_kwh"] == 22.5
    bad = dispatcher.handle(
        {"type": "voltems/settings/battery", "battery": {**form, "capacity_kwh": -1}}
    )
    assert bad["saved"] is False
    assert bad["errors"]


def test_panel_tariff_form_changes_the_simulation(dispatcher: Dispatcher) -> None:
    engine = dispatcher.engine
    form = {
        "osd": "tauron",
        "product": "tauron_sprzedaz/tauron_g13_2026",
        "meter_clock": "winter",
        "sell": {"multiplier": 1.23, "negative_as_zero": True},
    }
    assert dispatcher.handle({"type": "voltems/settings/tariff", **form})["saved"] is True
    assert (engine.config.osd, engine.config.product) == ("tauron", form["product"])
    assert engine.derived.selection.meter_clock == "winter"
    prices = dispatcher.handle({"type": "voltems/prices/get"})
    assert prices["tariff"]["tariff"] == "G13"
    dynamic = dispatcher.handle(
        {"type": "voltems/settings/tariff", **form, "dynamic": {"entity_id": "sensor.pstryk"}}
    )
    assert dynamic == {"saved": False, "errors": {"dynamic": "dynamic_invalid"}}
    wrong = dispatcher.handle({"type": "voltems/settings/tariff", **form, "osd": "enea"})
    assert wrong == {"saved": False, "errors": {"base": "tariff_invalid"}}


def test_panel_installation_form(dispatcher: Dispatcher) -> None:
    saved = dispatcher.handle(
        {"type": "voltems/settings/installation", "normal_variant": "zero_export_load"}
    )
    assert saved["saved"] is True
    view = dispatcher.handle({"type": "voltems/schedule/get"})
    assert view["installation"]["normal_variant"] == "zero_export_load"
    with pytest.raises(SimError):
        dispatcher.handle({"type": "voltems/settings/installation", "normal_variant": "x"})


def test_moving_the_clock_follows_one_battery_trajectory(dispatcher: Dispatcher) -> None:
    engine = dispatcher.engine
    anchor = engine.anchor
    tomorrow_one = datetime(2026, 12, 10, 1, 0, tzinfo=WARSAW)
    engine.configure(now=tomorrow_one)
    assert engine.anchor == anchor  # still played from the same week
    lived = engine.week().running(tomorrow_one)
    assert lived is not None
    assert engine.live().soc == pytest.approx(lived.soc_start, abs=0.1)
    totals = dispatcher.subscribe_payload()["today"]
    assert totals["since"].startswith("2026-12-10T00:00")
    assert totals["load_kwh"] < 5  # one hour of tomorrow, not today's whole day


def test_an_old_link_with_the_removed_start_soc_still_opens() -> None:
    # "Bateria 7 dni temu" left the bar (12.12): links that still carry it must keep working.
    config = SimConfig.from_dict({"house": "family_ev", "soc_midnight": 40})
    assert "soc_midnight" not in config.to_dict()
