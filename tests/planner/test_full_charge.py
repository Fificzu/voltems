"""Periodic full charge (D-168): history of full runs, the deadline, windows and the plan."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.voltems.auto_plan import (
    FULL_MARK,
    STORM_MARK,
    Adopted,
    adopt_reason,
    fit_notes,
)
from custom_components.voltems.planner.auto import (
    Plan,
    PlannerSettings,
    fit_slots,
    forbidden_charge_hours,
    make_plan,
    plan_schedule,
    schedule_cost,
)
from custom_components.voltems.planner.auto_settings import AutoSettings
from custom_components.voltems.planner.full_charge import (
    MAX_GAP,
    FullDemand,
    FullWindow,
    History,
    Run,
    demand,
    merge,
    runs_from_rows,
    status,
    windows,
)
from custom_components.voltems.planner.model import DaySchedule, Mode
from custom_components.voltems.planner.simulate import Action
from custom_components.voltems.planner.strategies import ArbitrageMode, Strategy

from .test_auto import (
    CAPS,
    INSTALL,
    LIMITS,
    OFFPEAK,
    PROFILES,
    SETTINGS,
    SUNNY,
    TZ,
    horizon,
    next_window,
)

T0 = datetime(2026, 12, 20, 4, tzinfo=UTC)
HOUR = timedelta(hours=1)
MINUTE = timedelta(minutes=1)


def feed(history: History, start: datetime, minutes: int, soc: float | None) -> History:
    for i in range(minutes):
        history = history.observe(soc, start + i * MINUTE)
    return history


# ── history ─────────────────────────────────────────────────────────────


def test_a_resting_full_battery_reading_99_still_counts() -> None:
    history = feed(History(), T0, 60, 100)
    history = feed(history, T0 + HOUR, 125, 99)
    (run,) = history.runs
    assert run.hours == pytest.approx(3, abs=0.1)
    assert history.last_full(3) == run.end


def test_a_dip_starts_the_time_over() -> None:
    history = feed(History(), T0, 120, 100)
    history = history.observe(98.9, T0 + 2 * HOUR)
    history = feed(history, T0 + 2 * HOUR + MINUTE, 120, 100)
    assert len(history.runs) == 2
    assert history.last_full(3) is None
    now = T0 + 4 * HOUR
    assert status(history, 10, 3, now).progress_h == pytest.approx(2, abs=0.05)


def test_unknown_soc_ends_a_run_only_after_the_gap() -> None:
    history = feed(History(), T0, 60, 100)
    later = T0 + HOUR + MAX_GAP - 2 * MINUTE
    assert len(history.observe(None, later).observe(100, later).runs) == 1  # a restart
    too_late = T0 + HOUR + MAX_GAP
    assert status(history, 10, 3, too_late).progress_h == 0
    assert len(history.observe(100, too_late).runs) == 2


def test_short_and_old_runs_are_dropped() -> None:
    history = feed(History(), T0, 5, 100).observe(90, T0 + 10 * MINUTE)
    assert history.runs == ()
    old = History((Run(T0 - timedelta(days=200), T0 - timedelta(days=199)),))
    assert len(old.observe(100, T0).runs) == 1


def test_history_survives_the_store_and_drops_rubbish() -> None:
    history = feed(History(), T0, 90, 100)
    assert History.from_dict(history.to_dict()) == history
    raw = {"runs": [["x", "y"], [1], None, [T0.isoformat(), (T0 + HOUR).isoformat()]]}
    assert History.from_dict(raw).runs == (Run(T0, T0 + HOUR),)
    assert History.from_dict("broken") == History()


def test_statistics_rows_become_runs() -> None:
    def row(hour: int, low: float | None) -> dict[str, float | None]:
        start = (T0 + hour * HOUR).timestamp()
        return {"start": start, "end": start + 3600, "min": low}

    rows = [row(0, 97), row(1, 99.2), row(2, 100), row(3, None), row(4, 99), row(5, 80)]
    assert runs_from_rows(rows) == (
        Run(T0 + HOUR, T0 + 3 * HOUR),
        Run(T0 + 4 * HOUR, T0 + 5 * HOUR),
    )


def test_the_past_extends_a_run_still_going_on() -> None:
    live = feed(History(), T0 + 2 * HOUR, 60, 100)
    joined = live.with_past([Run(T0, T0 + 2 * HOUR + 5 * MINUTE)])
    now = T0 + 3 * HOUR
    assert status(joined, 10, 3, now).progress_h == pytest.approx(3, abs=0.05)
    assert merge(joined.runs) == joined.runs


# ── deadline ────────────────────────────────────────────────────────────


def test_the_deadline_follows_the_last_long_enough_run() -> None:
    long, short = Run(T0, T0 + 4 * HOUR), Run(T0 + 24 * HOUR, T0 + 25 * HOUR)
    history = History((long, short))
    assert status(history, 10, 3, T0 + 48 * HOUR).due == long.end + timedelta(days=10)
    assert status(history, 10, 1, T0 + 48 * HOUR).due == short.end + timedelta(days=10)


def test_without_any_history_it_is_due_now() -> None:
    now = T0
    current = status(History(), 10, 3, now)
    assert (current.last_full, current.due) == (None, now)
    assert demand(current, 3) == FullDemand(due=now, hours=3)


def test_nothing_is_demanded_while_the_battery_is_full_long_enough() -> None:
    history = feed(History(), T0, 181, 100)
    assert demand(status(history, 1, 3, T0 + 180 * MINUTE), 3) is None


# ── windows ─────────────────────────────────────────────────────────────


def test_windows_need_a_full_battery_to_start_now_and_count_what_was_held() -> None:
    starts = [T0 + i * HOUR for i in range(10)]
    fractions = [0.5] + [1.0] * 9
    want = FullDemand(due=T0 + 100 * HOUR, hours=3, progress_h=1.6)
    held = windows(starts, fractions, want, full_now=True)
    assert held[0] == FullWindow(0, 2)  # 0.5 h + 1 h cover the 1.4 h left
    assert held[1] == FullWindow(1, 4)  # any later one starts over
    assert windows(starts, fractions, want, full_now=False)[0].first == 1
    assert held[-1].end == 10
    assert windows(starts[:2], fractions[:2], want, full_now=False) == []


# ── the plan ────────────────────────────────────────────────────────────

TUESDAY = datetime(2026, 12, 15, 10, tzinfo=TZ)
WINTER = [x * 0.15 for x in SUNNY]


def solve(
    soc: float,
    want: FullDemand | None,
    *,
    pv: list[float] = WINTER,
    settings: PlannerSettings = SETTINGS,
    start: datetime = TUESDAY,
) -> Plan:
    rows = horizon(start, 38, pv=pv)
    result = make_plan(
        rows[0].start,
        soc,
        rows,
        next_window(start + timedelta(hours=38)),
        settings,
        tz=TZ,
        full=want,
    )
    assert isinstance(result, Plan)
    return result


def hours_held(plan: Plan) -> list[int]:
    return [h.start.astimezone(TZ).hour for h in plan.hours if h.reason == "full_hold"]


ARBITRAGE = list(ArbitrageMode)


@pytest.mark.parametrize("arbitrage", ARBITRAGE)
def test_winter_fills_and_holds_in_the_cheap_night(arbitrage: ArbitrageMode) -> None:
    settings = replace(SETTINGS, arbitrage=arbitrage)
    want = FullDemand(due=TUESDAY + timedelta(hours=30), hours=3)
    plan = solve(45, want, settings=settings)
    assert "full_charge" in plan.notes
    assert plan.full_window is not None
    start, end = plan.full_window
    assert end - start == 3 * HOUR
    assert end <= want.due
    held = [h for h in plan.hours if start <= h.start < end]
    assert all(h.soc_start > 99.5 and h.soc_end > 99.5 for h in held)
    assert all(h.buy == OFFPEAK for h in plan.hours if h.action is Action.GRID_CHARGE)
    assert any(h.reason == "full_charge" for h in plan.hours)
    assert not any(h.action is Action.BATTERY_SELL for h in held)


def test_the_template_keeps_topping_up_in_one_slot_and_fits() -> None:
    plan = solve(45, FullDemand(due=TUESDAY + timedelta(hours=30), hours=3))
    schedule = plan_schedule(plan, PROFILES, SETTINGS, TZ)
    for hour in hours_held(plan):
        setting = schedule.hours[hour]
        assert (setting.mode, setting.tou_soc, setting.grid_charge) == (Mode.CHARGE, 100, True)
        assert setting.grid_charge_current_a == pytest.approx(98)  # the profile's 5 kW
    fitted = fit_slots(
        schedule,
        plan,
        settings=SETTINGS,
        tz=TZ,
        installation=INSTALL,
        limits=LIMITS,
        capabilities=CAPS,
        v_term=plan.v_term,
    )
    assert fitted is not None
    run = schedule_cost(fitted.schedule, plan, SETTINGS, TZ, plan.v_term)
    assert run.full_short_pp < 1


def test_a_sunny_day_does_it_without_the_grid() -> None:
    # Summer: PV fills the battery by noon and it stays full anyway: the charge is free.
    june = datetime(2026, 6, 16, 10, tzinfo=TZ)
    plan = solve(60, FullDemand(due=june + timedelta(hours=30), hours=3), pv=SUNNY, start=june)
    assert "full_charge" in plan.notes
    assert plan.full_window is not None
    assert 11 <= plan.full_window[0].astimezone(TZ).hour <= 14
    assert plan.objective == pytest.approx(solve(60, None, pv=SUNNY, start=june).objective)
    schedule = plan_schedule(plan, PROFILES, SETTINGS, TZ)
    sunny = [h for h in hours_held(plan) if SUNNY[h] > 1]
    assert sunny
    for hour in sunny:  # the PV tops it up, never the grid
        assert schedule.hours[hour].grid_charge is False
        assert schedule.hours[hour].tou_soc == 100


def test_an_overdue_charge_waits_for_the_cheap_night_but_not_for_the_next() -> None:
    plan = solve(45, FullDemand(due=TUESDAY - timedelta(days=5), hours=3))
    assert plan.full_window is not None
    end = plan.full_window[1].astimezone(TZ)
    assert (end.date(), end.hour <= 6) == ((TUESDAY + timedelta(days=1)).date(), True)
    assert all(h.buy == OFFPEAK for h in plan.hours if h.action is Action.GRID_CHARGE)


def test_a_hold_under_way_is_finished() -> None:
    # 06:00, the peak begins, 2.5 of 3 h done and the deadline has come: the house takes one
    # dear hour from the grid instead of starting over the next night.
    six = datetime(2026, 12, 15, 6, tzinfo=TZ)
    want = FullDemand(due=six, hours=3, progress_h=2.5)
    plan = solve(100, want, start=six)
    assert hours_held(plan) == [6]


def test_equal_windows_do_not_swap_places() -> None:
    want = FullDemand(due=TUESDAY + timedelta(hours=30), hours=3)
    first = solve(45, want)
    assert first.full_window is not None
    later = first.full_window[0] + HOUR
    kept = solve(45, replace(want, keep=later, stick_pln=0.2))
    assert kept.full_window is not None
    assert kept.full_window[0] == later


def test_too_little_time_is_said() -> None:
    weak = replace(SETTINGS, max_grid_charge_kw=0.5)
    plan = solve(20, FullDemand(due=TUESDAY, hours=3), settings=weak)
    assert "full_charge_incomplete" in plan.notes


def test_single_window_arbitrage_fills_only_in_the_cheap_zone() -> None:
    settings = replace(SETTINGS, arbitrage=ArbitrageMode.SINGLE)
    plan = solve(45, FullDemand(due=TUESDAY + timedelta(hours=30), hours=3), settings=settings)
    assert forbidden_charge_hours(plan_schedule(plan, PROFILES, settings, TZ), plan, TZ) == 0


@pytest.mark.parametrize("strategy", list(Strategy))
def test_no_demand_changes_nothing(strategy: Strategy) -> None:
    plan = solve(45, None, settings=replace(SETTINGS, strategy=strategy))
    assert plan.full_window is None
    assert not any(h.full_need for h in plan.hours)
    assert not {"full_charge", "full_charge_incomplete"} & set(plan.notes)


# ── adoption ────────────────────────────────────────────────────────────


def adopt(
    old: DaySchedule, plan: Plan, new: DaySchedule, key: str = "s", now: str = "s"
) -> str | None:
    adopted = Adopted(old, key, {h.start.isoformat(): h.soc_start for h in plan.hours})
    return adopt_reason(
        adopted,
        plan,
        new,
        settings=SETTINGS,
        signature=now,
        soc=plan.hours[0].soc_start,
        tz=TZ,
        v_term=plan.v_term,
        hysteresis_pln=0.2,
    )[0]


def test_a_schedule_that_would_cut_the_charge_short_is_replaced() -> None:
    # Cheaper without the hold, so money alone would keep the old schedule.
    want = FullDemand(due=TUESDAY + timedelta(hours=30), hours=3)
    plan = solve(45, want)
    old = plan_schedule(solve(45, None), PROFILES, SETTINGS, TZ)
    new = plan_schedule(plan, PROFILES, SETTINGS, TZ)
    assert adopt(old, plan, new) == "full_charge"
    assert adopt(new, plan, old) is None  # and never the other way round
    run = schedule_cost(old, plan, SETTINGS, TZ, plan.v_term)
    notes = fit_notes(plan, run.soc_path, run.soc_end, run.reserve_short_pp, run.full_short_pp)
    assert "fit_full_short" in notes
    assert "fit_reserve_short" not in notes


@pytest.mark.parametrize(
    ("old", "new", "reason"),
    [
        ("s", "s" + FULL_MARK, "full_charge"),
        ("s" + FULL_MARK, "s", "full_charge"),
        ("s" + STORM_MARK, "s" + STORM_MARK + FULL_MARK, "full_charge"),
        ("s" + FULL_MARK, "s" + STORM_MARK + FULL_MARK, "storm_reserve"),
        ("s" + FULL_MARK, "t" + FULL_MARK, "settings"),
    ],
)
def test_the_start_and_end_of_a_charge_replan_at_once(old: str, new: str, reason: str) -> None:
    plan = solve(45, None)
    schedule = plan_schedule(plan, PROFILES, SETTINGS, TZ)
    assert adopt(schedule, plan, schedule, old, new) == reason


def test_settings_are_validated() -> None:
    assert AutoSettings.from_dict({"strategy": "balanced"}).full_enabled is False
    loaded = AutoSettings.from_dict({"full_enabled": True, "full_days": 14, "full_hours": 2})
    assert (loaded.full_days, loaded.full_hours) == (14, 2)
    assert AutoSettings.from_dict(loaded.to_dict()) == loaded
    for bad in ({"full_days": 0}, {"full_days": 91}, {"full_hours": 0}, {"full_hours": 13}):
        with pytest.raises(ValueError, match="invalid full charge"):
            AutoSettings.from_dict(bad)
    with pytest.raises(TypeError):
        AutoSettings.from_dict({"full_enabled": "yes"})
