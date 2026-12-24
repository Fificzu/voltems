"""AUTO planning from plain inputs (pure; shared with the simulator, D-148).

``prepare`` gathers the planner's inputs (horizon, prices of the next day, limits, reserve) from
``ScheduleInputs``; ``compute`` runs the planner and fits the schedule into the inverter's slots.
``AutoService`` adds what only Home Assistant has: the statistics behind the grid energy in the
battery, adoption, logging and control.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, tzinfo
from itertools import takewhile
import time
from typing import Any, Final

from .data.prices import PriceHour
from .planner.auto import (
    FULL_SHORT_PP,
    RESERVE_AT_PP,
    TERMINAL_WINDOWS,
    Plan,
    PlanError,
    PlanHourInput,
    PlannerSettings,
    fit_slots,
    grid_sale_tolerance,
    make_plan,
    plan_schedule,
    schedule_cost,
)
from .planner.auto_settings import AutoSettings, planner_settings
from .planner.deposit import effective_buy
from .planner.full_charge import HOUR, FullDemand
from .planner.inputs import (
    build_horizon,
    cheap_days,
    horizon_end,
    reserve_floors,
    sell_estimates,
    storm_floors,
)
from .planner.model import HOURS_PER_DAY, DaySchedule, schedule_to_list
from .planner.settings import PROFILES_UNREADABLE, flat_schedule
from .schedule_view import ScheduleInputs, collect_hours

STORM_MARK: Final = "|storm"  # suffix of the settings signature while the storm reserve is on
FULL_MARK: Final = "|full"  # suffix while a periodic full charge is being planned (D-168)
SOC_DRIFT_PP: Final = 5.0
# A drift this large replaces the plan whatever the money says (D-140); a smaller one only when
# the adopted schedule, replayed from the SOC now, is worse by more than the hysteresis.
SOC_DRIFT_FORCE_PP: Final = 20.0
# The fitted schedule's SOC this far from the planner's path over the next 24 h is shown (D-152).
FIT_DEVIATION_PP: Final = 5.0


def settings_signature(inputs: ScheduleInputs, auto: AutoSettings) -> str:
    """Fingerprint the user's planning configuration; a change replans without hysteresis.

    Built from the configuration only: limits derived from live readings (battery voltage)
    change every run and would bypass the hysteresis (D-077).
    """
    return repr(
        (auto, inputs.battery, inputs.profiles, inputs.installation_settings, inputs.limits)
    )


def effective_buys(inputs: ScheduleInputs, rows: Sequence[PriceHour]) -> list[float | None]:
    """BUY as the planner weighs it, the deposit included (D-131); None stays unknown."""
    return [
        effective_buy(
            r.buy_final_pln_kwh,
            r.buy_distribution_pln_kwh,
            inputs.battery.deposit_on(r.start.astimezone(inputs.tz).date()),
        )
        if r.buy_final_pln_kwh is not None
        else None
        for r in rows
    ]


def cheap_days_of(inputs: ScheduleInputs, days: Iterable[date]) -> set[date]:
    """Days of ``days`` wholly in one zone of a multi-zone tariff (D-086)."""
    zones = {day: [r.zone for r in inputs.price_day(day)] for day in days}
    return cheap_days(zones, inputs.zone_count)


def reserve(
    inputs: ScheduleInputs, auto: AutoSettings, horizon: Sequence[PlanHourInput], *, storm: bool
) -> list[int] | None:
    """SOC floors per horizon hour: cheap-day reserve (D-086) and storm reserve (D-146)."""
    floors: list[int] | None = None
    if auto.reserve_enabled and horizon:
        days = {h.start.astimezone(inputs.tz).date() for h in horizon}
        floors = reserve_floors(
            horizon,
            inputs.tz,
            cheap_days_of(inputs, days),
            auto.reserve_soc,
            auto.reserve_ready_hour,
        )
    if storm and horizon:
        floors = storm_floors(floors, len(horizon), auto.storm_reserve_soc)
    return floors


@dataclass(frozen=True, slots=True)
class Prepared:
    """The planner's inputs for now."""

    auto: AutoSettings
    settings: PlannerSettings
    signature: str
    horizon: list[PlanHourInput]
    next_buys: list[float | None]  # BUY of the days after the horizon, hour by hour
    reserve: list[int] | None
    storm: bool
    full: FullDemand | None = None  # periodic full charge due within the horizon (D-168)


def full_due(
    inputs: ScheduleInputs,
    auto: AutoSettings,
    horizon: Sequence[PlanHourInput],
    full: FullDemand | None,
) -> FullDemand | None:
    """Return the full charge this plan must hold: only when due before the known hours end.

    Later, the next plans (with more hours) still find a cheap window in time, and a sunny day
    may do it for free. An inverter whose SOC settings stop below 100 % cannot hold it.
    """
    if full is None or not auto.full_enabled or inputs.limits.soc_max < 100:
        return None
    known = list(takewhile(lambda h: h.buy is not None and h.load is not None, horizon))
    if not known or full.due > known[-1].start + HOUR:
        return None
    return replace(full, stick_pln=auto.hysteresis_pln)


def prepare(
    inputs: ScheduleInputs, auto: AutoSettings, *, storm: bool, full: FullDemand | None = None
) -> Prepared:
    """Horizon, next day's BUY, limits and reserve for planning at ``inputs.now``."""
    installation, _missing = inputs.installation_settings.resolve(inputs.physical)
    settings = planner_settings(
        auto,
        battery=inputs.battery,
        profiles=inputs.profiles,
        installation=installation,
        soc_min=inputs.limits.soc_min,
        voltage=inputs.battery_voltage,
    )
    hours, history = collect_hours(inputs)
    end = horizon_end(inputs.now, inputs.tz)
    horizon = build_horizon(inputs.now, end, hours, sell_estimates(history, inputs.tz), inputs.tz)
    next_day = end.astimezone(inputs.tz).date()
    # The days after the horizon value the energy left at its end (D-153).
    full = full_due(inputs, auto, horizon, full)
    marks = (STORM_MARK if storm else "") + (FULL_MARK if full is not None else "")
    next_days = [next_day + timedelta(days=i) for i in range(TERMINAL_WINDOWS)]
    return Prepared(
        auto=auto,
        settings=settings,
        signature=settings_signature(inputs, auto) + marks,
        horizon=horizon,
        next_buys=[b for day in next_days for b in effective_buys(inputs, inputs.price_day(day))],
        reserve=reserve(inputs, auto, horizon, storm=storm),
        storm=storm,
        full=full,
    )


@dataclass(frozen=True, slots=True)
class Computed:
    """A plan made for now and fitted into the slots, before any adoption."""

    plan: Plan
    schedule: DaySchedule
    merges: int
    loss: float
    v_term: float
    planned_at: float  # perf_counter() after the planner, before slot fitting (D-103)
    soc_path: tuple[float, ...] = ()  # SOC at each plan hour's start under ``schedule`` (D-150)
    soc_end: float | None = None  # SOC at the end of the last plan hour under ``schedule``
    # The fitted schedule and plain self-use (Normal all day: what the inverter does without
    # VoltEMS) replayed by the same model over the horizon, each minus the energy left at its
    # end (20.12 review: the panel showed a cost, never what AUTO gains).
    fitted_cost: float | None = None
    baseline_cost: float | None = None

    def expected_soc(self) -> dict[str, float]:
        """Moment (ISO) -> SOC the fitted schedule should have then (drift reference).

        Each hour's start; the hour under way when planning (D-126) starts at the planning
        moment itself, the SOC read then (D-157).
        """
        path = self.soc_path or tuple(h.soc_start for h in self.plan.hours)
        points: dict[str, float] = {}
        for i, (hour, soc) in enumerate(zip(self.plan.hours, path, strict=False)):
            at = self.plan.created if i == 0 and hour.fraction < 1 else hour.start
            points[at.isoformat()] = soc
        return points

    def fitted_ends(self) -> tuple[float, ...]:
        """SOC at the end of each plan hour under the fitted schedule (empty when unknown)."""
        if not self.soc_path or self.soc_end is None:
            return ()
        return (*self.soc_path[1:], self.soc_end)


def fit_notes(
    plan: Plan,
    soc_path: Sequence[float],
    soc_end: float,
    reserve_short_pp: float,
    full_short_pp: float = 0.0,
) -> tuple[str, ...]:
    """List what the fitted schedule does differently from the planner's path (D-152).

    ``fit_reserve_short``: the six programs miss the reserve the plan reaches.
    ``fit_full_short``: they do not hold the periodic full charge (D-168). ``fit_deviates``:
    over the next 24 h the inverter's SOC parts from the plan by more than FIT_DEVIATION_PP.
    """
    notes: list[str] = []
    if reserve_short_pp > RESERVE_AT_PP:
        notes.append("fit_reserve_short")
    if full_short_pp > FULL_SHORT_PP:
        notes.append("fit_full_short")
    ends = (*soc_path[1:], soc_end)
    day = plan.hours[:HOURS_PER_DAY]
    if any(abs(end - h.soc_end) > FIT_DEVIATION_PP for h, end in zip(day, ends, strict=False)):
        notes.append("fit_deviates")
    return tuple(notes)


def compute(
    inputs: ScheduleInputs, prepared: Prepared, *, grid_kwh: float = 0.0, phase: int = 0
) -> Computed | tuple[str, str]:
    """Plan and fit the schedule; the error code (and a detail) of what stopped it otherwise.

    The heavy part of AUTO (the DP and slot merging): Home Assistant runs it in an executor.
    """
    if inputs.profiles_unreadable:
        # Planned with the entity maxima, the plan could be sent once the values read again.
        return PROFILES_UNREADABLE, ""
    settings = prepared.settings
    result = make_plan(
        inputs.now,
        inputs.soc,
        prepared.horizon,
        prepared.next_buys,
        settings,
        grid_kwh=grid_kwh,
        reserve=prepared.reserve,
        tz=inputs.tz,
        sale_phase=phase,
        storm=prepared.storm,
        full=prepared.full,
    )
    if isinstance(result, PlanError):
        return result.code, ""
    if prepared.storm:
        result = replace(result, notes=(*result.notes, "storm_reserve"))
    installation, missing = inputs.installation_settings.resolve(inputs.physical)
    if installation is None:
        return missing[0], ""
    planned_at = time.perf_counter()
    schedule = plan_schedule(result, inputs.profiles, settings, inputs.tz)
    v_term = result.v_term  # the price the DP valued the end with (D-153)
    fitted = fit_slots(
        schedule,
        result,
        settings=settings,
        tz=inputs.tz,
        installation=installation,
        limits=inputs.limits,
        capabilities=inputs.capabilities,
        v_term=v_term,
    )
    if fitted is None:
        return "cannot_fit", ""
    # The inverter follows the fitted schedule, not the planner's path: merged slots may charge
    # earlier, so the drift check expects what the schedule does (D-150).
    run = schedule_cost(fitted.schedule, result, settings, inputs.tz, v_term)
    baseline = schedule_cost(flat_schedule(inputs.profiles), result, settings, inputs.tz, v_term)
    notes = fit_notes(result, run.soc_path, run.soc_end, run.reserve_short_pp, run.full_short_pp)
    if notes:
        result = replace(result, notes=(*result.notes, *notes))
    return Computed(
        plan=result,
        schedule=fitted.schedule,
        merges=fitted.merges,
        loss=fitted.loss_pln,
        v_term=v_term,
        planned_at=planned_at,
        soc_path=run.soc_path,
        soc_end=run.soc_end,
        fitted_cost=run.cost,
        baseline_cost=baseline.cost,
    )


def plan_snapshot(computed: Computed, *, reason: str, gain: float | None) -> dict[str, Any]:
    """Serialise the adopted plan as the panel shows it (``auto/get``) and the Store keeps it."""
    plan = computed.plan
    return {
        "created": plan.created.isoformat(),
        "strategy": plan.strategy.value,
        "arbitrage": plan.arbitrage.value,
        "cost": round(plan.cost, 2),
        "terminal_value": round(plan.terminal_value, 2),
        "notes": list(plan.notes),
        "merges": computed.merges,
        "loss_pln": round(computed.loss, 2),
        "reason": reason,
        "gain_pln": round(gain, 2) if gain is not None else None,
        # What the panel shows as the plan's range and value (20.12 review, docs/12 pt 2).
        "horizon_end": (
            (plan.hours[-1].start + timedelta(hours=1)).isoformat() if plan.hours else None
        ),
        "fitted_cost": _rounded(computed.fitted_cost),
        "baseline_cost": _rounded(computed.baseline_cost),
        "vs_baseline_pln": (
            round(computed.baseline_cost - computed.fitted_cost, 2)
            if computed.baseline_cost is not None and computed.fitted_cost is not None
            else None
        ),
        "soc_end": _rounded(computed.soc_end, 1),
        # Hold of the periodic full charge in this plan (D-168).
        "full_window": (
            [moment.isoformat() for moment in plan.full_window]
            if plan.full_window is not None
            else None
        ),
        "hours": [
            _with_fitted(h.to_dict(), start, end)
            for h, start, end in zip(
                plan.hours,
                computed.soc_path or (None,) * len(plan.hours),
                computed.fitted_ends() or (None,) * len(plan.hours),
                strict=False,
            )
        ],
    }


def _rounded(value: float | None, digits: int = 2) -> float | None:
    return round(value, digits) if value is not None else None


def _with_fitted(hour: dict[str, Any], start: float | None, end: float | None) -> dict[str, Any]:
    """Add the SOC the inverter should follow under the fitted schedule (D-152)."""
    if start is None or end is None:
        return hour
    return {**hour, "fitted_soc_start": round(start, 1), "fitted_soc_end": round(end, 1)}


def preview_payload(computed: Computed, auto: AutoSettings, now: datetime) -> dict[str, Any]:
    """Describe what AUTO would plan now, for the Manual screen (``auto/preview``, D-125)."""
    return {
        "status": "ok",
        "computed_at": now.isoformat(),
        "strategy": auto.strategy.value,
        "hysteresis_pln": auto.hysteresis_pln,
        "schedule": schedule_to_list(computed.schedule),
        "merges": computed.merges,
        "merge_loss_pln": round(computed.loss, 2),
        # The planner's own hours (before fitting into 6 programs): action, SOC, reason.
        "plan_hours": [
            {
                "start": h.start.isoformat(),
                "action": h.action.value,
                "level": round(h.level, 3),
                "soc_start": round(h.soc_start, 1),
                "soc_end": round(h.soc_end, 1),
                "reason": h.reason,
                "fraction": round(h.fraction, 3),
            }
            for h in computed.plan.hours[:HOURS_PER_DAY]
        ],
    }


@dataclass(frozen=True, slots=True)
class Adopted:
    """What AUTO follows: the adopted schedule, its settings and the SOC it expects per hour."""

    schedule: DaySchedule
    settings_key: str | None
    expected_soc: Mapping[str, float]  # moment (ISO) -> planned SOC then (hour starts, D-157)


def adopt_reason(  # noqa: PLR0913 - explicit inputs of a pure function
    adopted: Adopted | None,
    plan: Plan,
    schedule: DaySchedule,
    *,
    settings: PlannerSettings,
    signature: str,
    soc: float | None,
    tz: tzinfo,
    v_term: float,
    hysteresis_pln: float,
) -> tuple[str | None, float | None]:
    """Why a new plan replaces the adopted one (None: keep it) and the gain when compared.

    In order: the first plan, changed settings, a large SOC drift, a sale of grid energy, a
    missed reserve (D-152) or full charge (D-168) the new schedule keeps, a gain of at least the
    hysteresis, a longer horizon (the adopted plan would run out, D-149).
    """
    if adopted is None:
        return "first", None
    if adopted.settings_key != signature:
        return _switched(adopted.settings_key or "", signature), None
    expected = _expected_now(adopted, plan)
    drift = abs(soc - expected) if soc is not None and expected is not None else 0.0
    if drift > SOC_DRIFT_FORCE_PP:
        return "soc_drift", None
    old = schedule_cost(adopted.schedule, plan, settings, tz, v_term)
    new = schedule_cost(schedule, plan, settings, tz, v_term)
    # The adopted schedule would sell grid energy on the new data (D-087): replace it
    # whatever the money says, the comparison would favour that very sale.
    if old.grid_sold_kwh > new.grid_sold_kwh + grid_sale_tolerance(settings):
        return "grid_sale", None
    # The adopted schedule would miss the reserve the new one keeps (D-152): the money favours
    # skipping the charge that fills it, so the hysteresis would keep the miss.
    if old.reserve_short_pp > RESERVE_AT_PP and new.reserve_short_pp < (
        old.reserve_short_pp - RESERVE_AT_PP
    ):
        return "reserve_short", None
    # Likewise a full charge the adopted schedule would cut short (D-168).
    if old.full_short_pp > new.full_short_pp + FULL_SHORT_PP:
        return "full_charge", None
    gain = old.cost - new.cost
    # Money alone never trades a kept reserve for a missed one (D-152), nor a full charge.
    worse_reserve = (
        new.reserve_short_pp > old.reserve_short_pp + RESERVE_AT_PP
        or new.full_short_pp > old.full_short_pp + FULL_SHORT_PP
    )
    if gain >= hysteresis_pln and not worse_reserve:
        # A drift is why the plans differ: keep naming it (D-073, D-140).
        return ("soc_drift" if drift > SOC_DRIFT_PP else "better"), gain
    if _reaches_further(plan, adopted):
        # The adopted plan would run out (D-149): without this a plan no better by the
        # hysteresis kept a plan made days ago, with no hours (history, expected SOC) left.
        return "horizon", gain
    return None, gain


def _switched(old: str, new: str) -> str:
    """Why the signature changed: the storm reserve (D-146), a full charge (D-168) or settings."""

    def split(signature: str) -> tuple[str, bool]:
        base = signature.removesuffix(FULL_MARK)
        return base.removesuffix(STORM_MARK), base.endswith(STORM_MARK)

    (old_base, old_storm), (new_base, new_storm) = split(old), split(new)
    if old_base != new_base:
        return "settings"
    return "storm_reserve" if old_storm != new_storm else "full_charge"


def _expected_now(adopted: Adopted, plan: Plan) -> float | None:
    """SOC the adopted schedule should have now, between its hour starts (D-150).

    AUTO runs every 15 minutes: within a charging hour the SOC read at :45 is far from the one
    expected at the hour's start, so compare with the straight line to the next hour. A plan
    adopted within the hour starts its line at the moment it was made (D-157): from 40 % at
    14:45 to 55 % at 15:00, 14:46 expects 41 %, not 51.5 %.
    """
    if not plan.hours:
        return None
    first = plan.hours[0]
    hour_end = first.start + timedelta(hours=1)
    now = first.start + timedelta(hours=1 - first.fraction)
    points = sorted((datetime.fromisoformat(k), v) for k, v in adopted.expected_soc.items())
    before = [(t, v) for t, v in points if first.start <= t <= now]
    if not before:
        return None  # the adopted plan says nothing about this hour
    t0, start = before[-1]
    end = next(((t, v) for t, v in points if now < t <= hour_end), None)
    if end is None:
        return start
    t1, soc1 = end
    return start + (soc1 - start) * ((now - t0) / (t1 - t0))


def _reaches_further(plan: Plan, adopted: Adopted) -> bool:
    """Tell whether the new plan covers hours the adopted one does not (a new day, new data)."""
    if not plan.hours:
        return False
    if not adopted.expected_soc:
        return True  # nothing known about the adopted plan's hours: renew it
    last = max(datetime.fromisoformat(k) for k in adopted.expected_soc)
    return plan.hours[-1].start > last
