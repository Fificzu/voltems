"""The simulated week (D-148): AUTO on forecasts, the house on reality, one battery throughout."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta
from itertools import pairwise
import json
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from custom_components.voltems.data.solcast import Estimate
from custom_components.voltems.planner.model import DaySchedule, schedule_to_list
from sim.voltems_sim import pv, reality
from sim.voltems_sim.config import SimConfig, Weather
from sim.voltems_sim.dispatch import Dispatcher, SimError
from sim.voltems_sim.engine import Engine, SimData
from sim.voltems_sim.replay import WEEK_DAYS, WEEK_START_SOC

WARSAW = ZoneInfo("Europe/Warsaw")
NOW = datetime(2026, 12, 9, 12, 30, tzinfo=WARSAW)
RCE = Path(__file__).parent.parent / "fixtures" / "rce" / "2026-11-05.json"


def make(weather: Weather = "variable", now: datetime = NOW) -> Dispatcher:
    records = json.loads(RCE.read_text(encoding="utf-8"))["value"]
    data = SimData(rce={date(2026, 11, 5): records})
    return Dispatcher(Engine(SimConfig(weather=weather), data, now))


@pytest.fixture(scope="module")
def dispatcher() -> Dispatcher:
    return make()


# ── reality ─────────────────────────────────────────────────────────────


def test_wobble_is_deterministic_and_bounded() -> None:
    values = [reality.wobble(f"load:{i}", 0.3) for i in range(500)]
    assert values == [reality.wobble(f"load:{i}", 0.3) for i in range(500)]
    assert all(0.7 <= v <= 1.3 for v in values)
    assert 0.97 < sum(values) / len(values) < 1.03  # no bias: the week uses what was modelled
    assert len(set(values)) > 400


def test_measured_pv_is_one_model_the_forecast_their_median() -> None:
    times = ["2026-06-15T11:00", "2026-06-15T12:00"]
    hourly: dict[str, Any] = {"time": times}
    for model, gti in (("icon_seamless", [600, None]), ("gfs_seamless", [300, 500])):
        hourly[f"global_tilted_irradiance_{model}"] = gti
        hourly[f"temperature_2m_{model}"] = [20.0, 20.0]
    payload = {"hourly": hourly}
    forecast = pv.from_open_meteo(payload, kwp=10)
    measured = reality.actual_pv_open_meteo(payload, 10, forecast)
    first, second = sorted(forecast)
    assert measured[first] == pytest.approx(pv.kwh(600, 10, 20.0), abs=1e-3)
    assert forecast[first].p50 == pytest.approx(pv.kwh(450, 10, 20.0), rel=0.05)
    assert measured[second] == forecast[second].p50  # the model has no value: the forecast


def test_manual_weather_wobbles_around_clear_sky() -> None:
    start = datetime(2026, 6, 15, 10, tzinfo=ZoneInfo("UTC"))
    hours = {start + timedelta(hours=i): Estimate(2.0, 1.4, 2.2) for i in range(48)}
    measured = reality.actual_pv_manual(hours)
    assert all(1.4 <= v <= 2.6 for v in measured.values())
    assert len(set(measured.values())) > 30


# ── the lived week ──────────────────────────────────────────────────────


def test_the_week_runs_from_midnight_a_week_ago_to_now(dispatcher: Dispatcher) -> None:
    engine = dispatcher.engine
    week = engine.week()
    assert week.start == datetime(2026, 12, 9 - WEEK_DAYS, 0, 0, tzinfo=WARSAW)
    assert week.hours[0].soc_start == WEEK_START_SOC
    # Hours are lived a segment at a time (up to the next planning); readers stop at now.
    assert week.running(engine.now) is not None
    assert week.lived(engine.now)[-1] is week.running(engine.now)
    starts = [h.start for h in week.hours]
    assert starts == [week.start + timedelta(hours=i) for i in range(len(starts))]


def test_the_battery_carries_on_from_hour_to_hour_and_day_to_day(dispatcher: Dispatcher) -> None:
    hours = dispatcher.engine.week().hours
    for before, after in pairwise(hours):
        assert after.soc_start == before.soc_end
    limits = dispatcher.engine.derived.limits
    assert all(limits.soc_min - 0.1 <= h.soc_end <= 100.0 for h in hours)


def test_every_hour_balances(dispatcher: Dispatcher) -> None:
    for hour in dispatcher.engine.week().hours:
        r = hour.record
        assert r.pv is not None
        assert r.load is not None
        assert r.imp is not None
        supply = r.pv + r.imp + (r.dis or 0.0)
        demand = r.load + (r.exp or 0.0) + (r.chg or 0.0)
        assert supply == pytest.approx(demand, abs=0.005)
        assert r.buy is not None  # the tariff prices every hour


def test_reality_differs_from_the_forecast(dispatcher: Dispatcher) -> None:
    engine = dispatcher.engine
    yesterday = engine.today - timedelta(days=1)
    rows = engine.forecast_day(yesterday)
    assert all(r.load_actual is not None for r in rows)
    assert any(r.load_actual != r.load for r in rows)
    assert any(r.pv_actual != (r.pv.p50 if r.pv else None) for r in rows)


def test_auto_adopts_first_then_plans_every_midnight(dispatcher: Dispatcher) -> None:
    events = dispatcher.engine.week().events
    assert events[0].key == "auto_plan_adopted"
    assert events[0].params["reason"] == "first"
    assert events[0].ts == dispatcher.engine.week().start
    reasons = {e.params.get("reason") for e in events}
    assert reasons <= {"first", "better", "soc_drift", "grid_sale", "horizon"}


def test_the_same_inputs_give_the_same_week() -> None:
    a, b = make().engine.week(), make().engine.week()
    assert [h.record for h in a.hours] == [h.record for h in b.hours]
    assert a.planned == b.planned


def test_moving_the_clock_continues_the_week_instead_of_replaying_it() -> None:
    engine = make().engine
    week = engine.week()
    lived = list(week.hours)
    engine.configure(now=NOW + timedelta(hours=20))
    assert engine.week() is week  # continued, not replayed
    assert week.hours[: len(lived)] == lived
    engine.configure(now=NOW - timedelta(hours=5))
    running = engine.live().hour
    assert running is not None
    assert running.start <= engine.now  # an earlier now reads less of the same week
    engine.configure(SimConfig(weather="cloudy"))
    assert engine.week() is not week  # a new house lives a new week


# ── the panel's commands ────────────────────────────────────────────────


def test_today_is_the_same_in_the_feed_and_the_statistics(dispatcher: Dispatcher) -> None:
    today = dispatcher.subscribe_payload()["today"]
    stats = dispatcher.handle({"type": "voltems/stats/get", "period": "day"})
    assert today["load_kwh"] == pytest.approx(stats["totals"]["load_kwh"], abs=0.05)
    assert today["grid_import_kwh"] == pytest.approx(stats["totals"]["import_kwh"], abs=0.05)
    assert stats["next"] is None
    money = dispatcher.subscribe_payload()["prices"]["today_money"]
    assert money["bought_pln"] == pytest.approx(stats["totals"]["bought_pln"], abs=0.01)


def test_statistics_of_the_week(dispatcher: Dispatcher) -> None:
    engine = dispatcher.engine
    yesterday = engine.today - timedelta(days=1)
    day = dispatcher.handle(
        {"type": "voltems/stats/get", "period": "day", "date": yesterday.isoformat()}
    )
    assert day["totals"]["hours"] == 24
    assert len(day["buckets"]) == 24
    assert day["next"] == engine.today.isoformat()
    first = engine.week().start.astimezone(WARSAW).date()
    oldest = dispatcher.handle(
        {"type": "voltems/stats/get", "period": "day", "date": first.isoformat()}
    )
    assert oldest["prev"] is None  # nothing before the week
    month = dispatcher.handle({"type": "voltems/stats/get", "period": "month"})
    assert month["totals"]["missing"] == 0  # days before the week are empty, not missing


def test_plan_against_reality_of_a_past_day(dispatcher: Dispatcher) -> None:
    day = dispatcher.engine.today - timedelta(days=WEEK_DAYS)
    history = dispatcher.handle({"type": "voltems/auto/history", "date": day.isoformat()})
    assert history["prev"] is None
    planned = [h for h in history["hours"] if h["planned"] is not None]
    assert planned
    assert all(h["actual"] is not None for h in planned)
    assert history["hours"][0]["soc_actual"] == WEEK_START_SOC
    with pytest.raises(SimError, match="last week"):
        dispatcher.handle(
            {"type": "voltems/auto/history", "date": (day - timedelta(days=1)).isoformat()}
        )


def test_review_of_the_week(dispatcher: Dispatcher) -> None:
    review = dispatcher.handle({"type": "voltems/auto/review"})
    assert len(review["days"]) == 7
    assert review["days"][0]["date"] == dispatcher.engine.today.isoformat()
    assert review["totals"]["planned_hours"] > 100
    assert 0 < review["totals"]["load_accuracy"] <= 1


# ── Manual: the inverter runs what the visitor sent (12.12) ─────────────


def _charge_at(dispatcher: Dispatcher, *hours: int) -> None:
    engine = dispatcher.engine
    profiles = engine.profiles or engine.derived.profiles
    draft = list(engine.inputs().initial_draft().hours)
    for hour in hours:
        draft[hour] = profiles.charge
    dispatcher.handle(
        {"type": "voltems/schedule/save", "hours": schedule_to_list(DaySchedule(tuple(draft)))}
    )


def test_a_sent_manual_schedule_runs_from_the_click() -> None:
    late = datetime(2026, 12, 9, 22, 30, tzinfo=WARSAW)
    dispatcher = make(now=late)
    engine = dispatcher.engine
    before = engine.live().soc
    lived = [h for h in engine.week().hours if h.start < late - timedelta(hours=1)]
    dispatcher.handle({"type": "voltems/auto/mode", "mode": "manual"})
    _charge_at(dispatcher, 22, 23)
    assert engine.live().soc == before  # Manual alone changes nothing: the plan keeps running
    dispatcher.handle({"type": "voltems/schedule/mark_applied", "source": "draft"})
    assert engine.live().soc == before  # no jump at the click
    assert engine.week().hours[: len(lived)] == lived  # the past is the past
    engine.configure(now=late + timedelta(minutes=29))
    assert engine.live().soc > before + 5  # charging since the click


def test_back_to_auto_keeps_what_manual_did() -> None:
    late = datetime(2026, 12, 9, 22, 30, tzinfo=WARSAW)
    dispatcher = make(now=late)
    engine = dispatcher.engine
    dispatcher.handle({"type": "voltems/auto/mode", "mode": "manual"})
    _charge_at(dispatcher, 22, 23)
    dispatcher.handle({"type": "voltems/schedule/mark_applied", "source": "draft"})
    engine.configure(now=late + timedelta(minutes=50))
    charged = engine.live().soc
    dispatcher.handle({"type": "voltems/auto/mode", "mode": "auto"})
    assert engine.live().soc == charged  # nothing is undone
    replans = [e for e in engine.week().events if e.ts == engine.now]
    assert replans  # AUTO plans again at once, from the SOC Manual left


def test_the_battery_works_at_full_power_then_rests_within_the_hour() -> None:
    # A 15 kWh battery charged at 200 A fills in about 20 minutes of the hour: the panel shows
    # the inverter's power then the house alone, not the hour's mean (12.12, "only 6.92 kW").
    config = SimConfig.from_dict(
        {"house": "heat_pump_evening", "inverter": "sun-12k-sg04lp3", "battery_kwh": 15}
    )
    config = replace(config, weather="variable")
    records = json.loads(RCE.read_text(encoding="utf-8"))["value"]
    start = datetime(2026, 12, 9, 21, 0, tzinfo=WARSAW)
    dispatcher = Dispatcher(Engine(config, SimData(rce={date(2026, 11, 5): records}), start))
    engine = dispatcher.engine
    profiles = engine.profiles or engine.derived.profiles
    charge = replace(profiles.charge, grid_charge_current_a=200.0, charge_current_a=240.0)
    draft = list(engine.inputs().initial_draft().hours)
    draft[21] = draft[22] = charge
    dispatcher.handle({"type": "voltems/auto/mode", "mode": "manual"})
    dispatcher.handle(
        {"type": "voltems/schedule/save", "hours": schedule_to_list(DaySchedule(tuple(draft)))}
    )
    dispatcher.handle({"type": "voltems/schedule/mark_applied", "source": "draft"})

    def state_at(minute: int) -> dict[str, float]:
        engine.configure(now=start + timedelta(hours=1, minutes=minute))
        state: dict[str, float] = dispatcher.subscribe_payload()["state"]
        return state

    early, late = state_at(5), state_at(55)
    hour = engine.live().hour
    assert hour is not None
    assert len(hour.parts) == 2  # full power, then rest
    assert hour.soc_end == pytest.approx(100.0, abs=0.2)
    assert early["battery_power_w"] == pytest.approx(-200 * 51.2, rel=0.01)  # full power
    assert late["battery_power_w"] == 0  # full: the battery rests
    assert late["battery_soc"] == pytest.approx(100.0, abs=0.2)
    assert late["grid_power_w"] == pytest.approx(late["load_power_w"] - late["pv_power_w"], abs=1)
    whole = hour.at(start + timedelta(hours=2))
    assert whole == hour.record  # the hour's totals are what they were


def test_a_send_mid_hour_shows_at_once_at_full_power() -> None:
    # On voltems.pl (12.12) a charge sent at 0:33 showed nothing until the clock moved (a stale
    # "now"), then the hour's mean (6-7 kW) instead of the charging power.
    config = SimConfig.from_dict(
        {"house": "heat_pump_evening", "inverter": "sun-12k-sg04lp3", "battery_kwh": 15}
    )
    config = replace(config, weather="variable")
    records = json.loads(RCE.read_text(encoding="utf-8"))["value"]
    now = datetime(2026, 12, 9, 0, 33, 12, tzinfo=WARSAW)
    dispatcher = Dispatcher(Engine(config, SimData(rce={date(2026, 11, 5): records}), now))
    dispatcher.handle({"type": "voltems/auto/mode", "mode": "manual"})
    before = dispatcher.subscribe_payload()["state"]
    view = dispatcher.handle({"type": "voltems/schedule/get"})
    charge = {**view["profiles"]["charge"], "grid_charge_current_a": 200, "charge_current_a": 240}
    hours = [charge if i in (0, 1) else h for i, h in enumerate(view["draft"])]
    dispatcher.handle({"type": "voltems/schedule/save", "hours": hours})
    dispatcher.handle({"type": "voltems/schedule/mark_applied", "source": "draft"})

    state = dispatcher.subscribe_payload()["state"]  # the clock has not moved
    assert state["battery_soc"] == before["battery_soc"]
    assert state["battery_power_w"] == pytest.approx(-200 * 51.2, rel=0.01)
    assert state["grid_power_w"] > 10_000
