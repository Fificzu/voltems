"""AUTO planner: inputs -> optimal hourly plan -> 24 h schedule that fits the ToU slots (04).

Pure functions. The horizon runs from the current hour to the end of tomorrow; BUY prices come
from the tariff (known days ahead), unknown SELL hours are estimated by the caller. Energy left
in the battery at the end is valued by the BUY prices of the next three windows (the cheaper of
refilling it and using it, D-153), so the plan neither empties the battery at the horizon nor
charges for nothing (D-071: no night charging before a weekend that is cheap all day).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta, tzinfo
import math
import statistics
from typing import Any, Final

from ..adapter.capabilities import Capabilities
from .compiler import compile_tou, hour_ranges
from .deposit import effective_buy
from .dp import (
    CHEAP_DAY_SHORTFALL_PLN_KWH,
    COARSE,
    RESERVE_SHORTFALL_PLN_KWH,
    DpResult,
    Grid,
    Step,
    optimize,
)
from .full_charge import FULL_SOC, FullDemand, FullWindow, late_cost, pick, shortlist, windows
from .model import HOURS_PER_DAY, DaySchedule, HourSetting, Installation, Limits, PvExport
from .settings import Profiles
from .simulate import (
    EFF_CHARGE,
    EFF_DISCHARGE,
    Action,
    Battery,
    HourInputs,
    origin_after,
    simulate_hour,
)
from .slot import HourFlows, slot_inputs, slot_run
from .strategies import ArbitrageMode, Strategy, params

CHEAPEST_HOURS: Final = 4  # v_term: refill at the mean of a window's cheapest BUY hours
DEAREST_HOURS: Final = 4  # v_term: use against the mean of a window's dearest BUY hours
# v_term: windows (24 h each) after the horizon it looks at; three reach Monday from Thursday
# (D-153: a G12w weekend between the horizon and the next charging night).
TERMINAL_WINDOWS: Final = 3
MAX_MERGES: Final = 30
HOLD_PRICE_STEP: Final = 0.01  # PLN/kWh: a later price this much higher explains a hold
RESERVE_AT_PP: Final = 5.0  # SOC this close to the cheap-day reserve counts as at it
SELL_NOTHING_KWH: Final = 0.05  # a "sale" selling less from the battery only exports PV
# A schedule replayed on new data may sell grid energy (D-087). The template's SOC steps are 1 %,
# so a little is rounding; beyond this many points of SOC the old schedule must be replaced.
GRID_SALE_TOLERANCE_PP: Final = 2.0
GRID_SALE_PENALTY_PLN_KWH: Final = 5.0  # slot merging: avoid merges that sell grid energy
# Slot merging: per kWh below the reserve the plan reached, per hour (D-152). The replay values
# energy, not the reserve, so without it merging could drop the charge that fills it (12.12).
RESERVE_SHORT_PENALTY_PLN_KWH: Final = 5.0
# Periodic full charge (D-168): a plan or schedule this far below 100 % does not hold it.
FULL_SHORT_PP: Final = 1.0
# Every window is priced by a whole DP pass on the coarse grid; only this many, the best ones,
# on the plan's own grid.
FULL_EXACT_WINDOWS: Final = 4


@dataclass(frozen=True, slots=True)
class PlanHourInput:
    """One hour of the horizon (kWh, PLN/kWh; None = unknown)."""

    start: datetime  # UTC
    buy: float | None
    sell: float | None
    sell_estimated: bool
    pv_p10: float | None
    pv_p50: float | None
    load: float | None
    zone: str | None = None  # tariff zone of the BUY price (D-088: cheapest-zone charging)
    fraction: float = 1.0  # share of the hour still ahead (the current hour, D-126)
    buy_distribution: float | None = None  # cash part of BUY (D-131)
    deposit_value: float = 1.0  # what a zloty of deposit is worth (D-131)

    @property
    def buy_eff(self) -> float | None:
        """BUY as the planner weighs it (D-131)."""
        return (
            effective_buy(self.buy, self.buy_distribution, self.deposit_value)
            if self.buy is not None
            else None
        )


@dataclass(frozen=True, slots=True)
class ActionLimits:
    """Power limits (kW) of one mode profile: what the inverter gets in that mode's hours."""

    charge_kw: float  # PV charging (and grid charging on top of it)
    discharge_kw: float  # delivered, after battery losses (D-123)
    export_kw: float


@dataclass(frozen=True, slots=True)
class PlannerSettings:
    """Everything that shapes a plan besides the hourly inputs.

    ``max_*`` are the Normal profile's limits (normal work, hold). Grid charging and battery
    sales run with the Charge and Sell profiles' limits (``charge_limits``, ``sell_limits``;
    None = the Normal profile's), as the schedule hours AUTO builds from them (D-156).
    """

    strategy: Strategy
    arbitrage: ArbitrageMode
    capacity_kwh: float
    reserve_soc: int
    wear_pln_kwh: float
    sell_margin_pln_kwh: float  # least profit per kWh sold from the battery (D-130)
    min_export_price: float  # PV surplus export threshold (Normal profile)
    min_sell_price: float  # battery selling threshold (Sell profile)
    max_charge_kw: float
    max_discharge_kw: float
    max_grid_charge_kw: float
    max_export_kw: float
    voltage_v: float = 51.2
    slot_power_w: int | None = None  # ToU slot power: caps the discharge (D-123)
    eff_charge: float = EFF_CHARGE
    eff_discharge: float = EFF_DISCHARGE
    soc_min: int = 0
    charge_limits: ActionLimits | None = None
    sell_limits: ActionLimits | None = None

    def limits(self, action: Action) -> ActionLimits:
        """Power limits of the profile that runs ``action`` (D-156)."""
        if action is Action.GRID_CHARGE and self.charge_limits is not None:
            return self.charge_limits
        if action is Action.BATTERY_SELL and self.sell_limits is not None:
            return self.sell_limits
        return ActionLimits(self.max_charge_kw, self.max_discharge_kw, self.max_export_kw)

    @property
    def floor_soc(self) -> int:
        """Reserve plus the strategy's extra reserve."""
        extra = params(self.strategy, arbitrage=self.arbitrage).extra_reserve_pp
        return min(100, max(self.reserve_soc, self.soc_min) + extra)


@dataclass(frozen=True, slots=True)
class PlannedHour:
    """One hour of the plan with its reason (i18n key + params)."""

    start: datetime
    action: Action
    level: float
    soc_start: float
    soc_end: float
    buy: float
    sell: float | None
    sell_estimated: bool
    pv: float
    load: float
    grid_import: float
    grid_export: float
    cost: float
    reason: str
    reason_params: dict[str, Any] = field(default_factory=dict)
    reserve_soc: int = 0  # cheap-day reserve floor of this hour (D-086), 0 = none
    grid_kwh: float = 0.0  # grid-origin energy in the battery at the start (D-085)
    fraction: float = 1.0  # share of the hour planned (the current hour: what is left, D-126)
    buy_distribution: float | None = None  # cash part of BUY (D-131)
    deposit_value: float = 1.0  # what a zloty of deposit is worth (D-131)
    # Grid charging allowed this hour (single-window arbitrage: the cheapest zone only, D-088).
    # Slot fitting must not carry a charging slot into an hour where it is not (D-155).
    charge_ok: bool = True
    # Periodic full charge (D-168): the hour must end full (``reserve_soc`` is 100 then).
    full_need: bool = False

    @property
    def buy_eff(self) -> float:
        """BUY as the planner weighs it (D-131)."""
        return effective_buy(self.buy, self.buy_distribution, self.deposit_value)

    def to_dict(self) -> dict[str, Any]:
        """Serialise for the Store and the panel."""
        return {
            "start": self.start.isoformat(),
            "action": self.action.value,
            "level": self.level,
            "soc_start": round(self.soc_start, 1),
            "soc_end": round(self.soc_end, 1),
            "buy": self.buy,
            "sell": self.sell,
            "sell_estimated": self.sell_estimated,
            "pv": round(self.pv, 3),
            "load": round(self.load, 3),
            "grid_import": round(self.grid_import, 3),
            "grid_export": round(self.grid_export, 3),
            "cost": round(self.cost, 4),
            "reason": self.reason,
            "reason_params": self.reason_params,
            "reserve_soc": self.reserve_soc,
            "grid_kwh": round(self.grid_kwh, 2),
            "fraction": round(self.fraction, 3),
            "deposit_value": self.deposit_value,
        }


@dataclass(frozen=True, slots=True)
class Plan:
    """Result of one planning run."""

    created: datetime
    strategy: Strategy
    arbitrage: ArbitrageMode
    hours: tuple[PlannedHour, ...]
    cost: float
    terminal_value: float
    notes: tuple[str, ...] = ()
    v_term: float = 0.0  # PLN per stored kWh left at the end (D-153)
    # Start and end of the periodic full charge's hold (D-168); None = not in this plan.
    full_window: tuple[datetime, datetime] | None = None

    @property
    def objective(self) -> float:
        """Cost minus the value of the energy left (what the DP minimised)."""
        return self.cost - self.terminal_value


@dataclass(frozen=True, slots=True)
class PlanError:
    """Why no plan could be made (fail-closed)."""

    code: str


def _battery(settings: PlannerSettings) -> Battery:
    floor = settings.capacity_kwh * settings.floor_soc / 100
    return Battery(
        capacity_kwh=settings.capacity_kwh,
        floor_kwh=floor,
        eff_charge=settings.eff_charge,
        eff_discharge=settings.eff_discharge,
        wear_pln_kwh=settings.wear_pln_kwh,
        sell_margin_pln_kwh=settings.sell_margin_pln_kwh,
    )


def _inputs(
    hour: PlanHourInput, settings: PlannerSettings, pv: float, action: Action = Action.SELF_USE
) -> HourInputs:
    """Hour inputs with the limits of ``action``'s profile (D-156).

    The current hour counts only the part still ahead (D-126).
    """
    sell = hour.sell if hour.sell is not None else 0.0
    f = hour.fraction
    limits = settings.limits(action)
    return HourInputs(
        pv_kwh=pv * f,
        load_kwh=(hour.load or 0.0) * f,
        buy=hour.buy or 0.0,
        sell=sell,
        export_allowed=hour.sell is not None and sell > 0 and sell >= settings.min_export_price,
        max_charge_kwh=limits.charge_kw * f,
        max_discharge_kwh=limits.discharge_kw * f,
        max_grid_charge_kwh=settings.max_grid_charge_kw * f,
        max_export_kwh=limits.export_kw * f,
        buy_distribution=hour.buy_distribution or 0.0,
        deposit=hour.deposit_value,
    )


def _window_value(buys: Sequence[float], later: float | None, settings: PlannerSettings) -> float:
    """PLN per stored kWh at the start of a window (D-153).

    A stored kWh is worth what it saves: used on the house in the window's dear hours, or kept
    for a later window (``later``). It is never worth more than refilling it from the grid in
    the window's cheap hours: above that, charging at the end of the horizon looks like profit
    (SAFETY's x1.2 charged to 100 %) and on a flat tariff holding beat using (G11: idle battery).
    """
    known = sorted(buys)
    cheap, dear = known[:CHEAPEST_HOURS], known[-DEAREST_HOURS:]
    refill = statistics.fmean(cheap) / settings.eff_charge
    use = statistics.fmean(dear) * settings.eff_discharge - settings.wear_pln_kwh
    keep = use if later is None else max(use, later)
    return min(refill, keep)


def terminal_price(
    next_buys: Sequence[float | None], horizon_buys: Sequence[float], settings: PlannerSettings
) -> float:
    """PLN per stored kWh left at the end of the horizon, x the strategy's coef (D-153).

    ``next_buys`` are the BUY prices of the hours right after the horizon, in order; they are
    read in windows of 24 h, up to TERMINAL_WINDOWS, until one has no known price. With none
    known, the horizon's own prices stand in for the next window.
    """
    windows: list[list[float]] = []
    for i in range(0, len(next_buys), HOURS_PER_DAY):
        known = [b for b in next_buys[i : i + HOURS_PER_DAY] if b is not None]
        if not known:
            break
        windows.append(known)
        if len(windows) == TERMINAL_WINDOWS:
            break
    if not windows:
        if not horizon_buys:
            return 0.0
        windows = [list(horizon_buys)]
    value: float | None = None
    for window in reversed(windows):
        value = _window_value(window, value, settings)
    assert value is not None
    coef = params(settings.strategy, arbitrage=settings.arbitrage).v_term_coef
    return value * coef


def _reason(
    step_action: Action,
    inputs: HourInputs,
    result_export: float,
    later_max_buy: float,
    s: PlannerSettings,
) -> tuple[str, dict[str, Any]]:
    surplus = inputs.pv_kwh > inputs.load_kwh
    if step_action is Action.GRID_CHARGE:
        return "grid_charge", {"buy": inputs.buy, "later": later_max_buy}
    if step_action is Action.BATTERY_SELL:
        return "battery_sell", {"sell": inputs.sell}
    if result_export > 0:
        return "self_use_export", {"sell": inputs.sell}
    if surplus and not inputs.export_allowed:
        return "export_blocked", {"sell": inputs.sell, "min": s.min_export_price}
    return "self_use", {"buy": inputs.buy}


def _hold_reason(
    t: int,
    steps: Sequence[Step],
    hours: Sequence[PlanHourInput],
    inputs: Sequence[HourInputs],
    s: PlannerSettings,
) -> tuple[str, dict[str, Any]]:
    """Why the battery is held (D-078): a later sale, a dearer later hour, or wear and losses.

    When the battery's grid energy alone would cover the house this hour (the house takes it
    first, D-085), holding keeps grid energy, not the energy for a sale (D-087).
    """
    deficit = max(0.0, inputs[t].load_kwh - inputs[t].pv_kwh)
    grid_first = steps[t].g_start > 0 and steps[t].g_start * s.eff_discharge >= deficit
    sale = next(
        (hours[i] for i in range(t + 1, len(steps)) if steps[i].action is Action.BATTERY_SELL),
        None,
    )
    if sale is not None and not grid_first:
        return "hold_for_sale", {"at": sale.start.isoformat(), "sell": sale.sell}
    buy = inputs[t].buy
    later_max_buy = max((i.buy for i in inputs[t + 1 :]), default=buy)
    if later_max_buy >= buy + HOLD_PRICE_STEP:
        return "hold", {"buy": buy, "later": later_max_buy}
    return "hold_wear", {"buy": buy, "wear": s.wear_pln_kwh}


def _reserve_served(t: int, steps: Sequence[Step], reserve_soc: Sequence[int]) -> int:
    """Reserve (SOC %) the energy stored in hour ``t`` waits for; 0 when it is used before.

    A charge serves the next reserve only if the battery is not discharged in between (D-157):
    a night charge for tomorrow's peak is not for a cheap-day reserve 36 hours later.
    """
    for i in range(t, len(steps)):
        if reserve_soc[i]:
            return reserve_soc[i]
        if i > t and steps[i].result.discharge > SELL_NOTHING_KWH:
            return 0
    return 0


def _hour_reason(  # noqa: PLR0913, PLR0917 - the plan around the hour is needed
    t: int,
    steps: Sequence[Step],
    hours: Sequence[PlanHourInput],
    inputs: Sequence[HourInputs],
    s: PlannerSettings,
    reserve_soc: Sequence[int],
    window: FullWindow | None = None,
) -> tuple[str, dict[str, Any]]:
    """Reason of hour ``t``.

    The full charge first (D-168), then the cheap-day reserve (D-086), then the action's own.
    """
    step = steps[t]
    if window is not None and window.needs(t) and 100 * step.e_start >= FULL_SOC * s.capacity_kwh:
        return "full_hold", {}
    if (
        window is not None
        and step.action is Action.GRID_CHARGE
        and t < window.first
        and not any(steps[i].result.discharge > SELL_NOTHING_KWH for i in range(t, window.first))
    ):
        return "full_charge", {}
    soc_end = 100 * step.result.e_end / s.capacity_kwh
    upcoming = _reserve_served(t, steps, reserve_soc)
    at_reserve = reserve_soc[t] and soc_end <= reserve_soc[t] + RESERVE_AT_PP
    if at_reserve and step.action in (Action.SELF_USE, Action.HOLD):
        return "reserve_hold", {"soc": reserve_soc[t]}
    if step.action is Action.GRID_CHARGE and upcoming and soc_end <= upcoming + RESERVE_AT_PP:
        return "reserve_charge", {"soc": upcoming}
    if step.action is Action.HOLD:
        return _hold_reason(t, steps, hours, inputs, s)
    sold = step.result.discharge * s.eff_discharge - step.result.to_load
    if step.action is Action.BATTERY_SELL and sold <= SELL_NOTHING_KWH:
        # At the floor: the "sale" only sends the PV surplus to the grid (D-136).
        return "pv_export", {"sell": inputs[t].sell}
    later = max((i.buy for i in inputs[t + 1 :]), default=inputs[t].buy)
    return _reason(step.action, inputs[t], step.result.grid_export, later, s)


def _pv_and_notes(usable: Sequence[PlanHourInput], quantile: str) -> tuple[list[float], list[str]]:
    """PV per hour for the strategy (unknown -> 0, pessimistic) and notes on missing data."""
    notes: list[str] = []
    pvs: list[float] = []
    for hour in usable:
        pv = hour.pv_p10 if quantile == "p10" else hour.pv_p50
        pvs.append(pv if pv is not None else 0.0)
    if any((h.pv_p10 if quantile == "p10" else h.pv_p50) is None for h in usable):
        notes.append("pv_missing")
    if any(h.sell_estimated for h in usable):
        notes.append("sell_estimated")
    if any(h.sell is None for h in usable):
        notes.append("sell_unknown")
    return pvs, notes


def cheapest_zone_hours(hours: Sequence[PlanHourInput]) -> list[bool]:
    """Hours in the tariff's cheapest zone (lowest mean BUY over ``hours``); unknown zone = no.

    Single-window arbitrage charges from the grid only there (D-088): G12w nights and weekends,
    every hour of a one-zone tariff.
    """
    by_zone: dict[str, list[float]] = {}
    for hour in hours:
        if hour.zone is not None and hour.buy is not None:
            by_zone.setdefault(hour.zone, []).append(hour.buy)
    if not by_zone:
        return [False] * len(hours)
    cheapest = min(by_zone, key=lambda zone: statistics.fmean(by_zone[zone]))
    return [hour.zone == cheapest for hour in hours]


@dataclass(frozen=True, slots=True)
class _Problem:
    """What the DP solves for this plan, before any periodic full charge."""

    e0: float
    inputs: list[HourInputs]
    action_inputs: dict[Action, list[HourInputs]]
    battery: Battery
    allowed: frozenset[Action]
    v_term: float
    min_sell_price: float
    floors: list[float]
    shortfall_rate: float
    track_origin: bool
    grid_kwh: float
    charge_ok: list[bool] | None
    sale_days: list[int] | None
    phase0: int

    def charge_allowed(self, window: FullWindow | None) -> list[bool] | None:
        """Hours with grid charging: a held full battery may be topped up in any zone (D-168)."""
        if self.charge_ok is None or window is None:
            return self.charge_ok
        return [ok or window.holds(t) for t, ok in enumerate(self.charge_ok)]

    def solve(self, window: FullWindow | None = None, grid: Grid = Grid()) -> DpResult:  # noqa: B008 - frozen
        """Optimal plan holding the battery full in ``window``."""
        n = len(self.inputs)
        full = [window.needs(t) for t in range(n)] if window is not None else None
        floors = self.floors
        if full is not None:
            floors = [self.battery.max_kwh if full[t] else f for t, f in enumerate(floors)]
        return optimize(
            self.e0,
            self.inputs,
            self.battery,
            allowed=self.allowed,
            v_term=self.v_term,
            min_sell_price=self.min_sell_price,
            track_origin=self.track_origin,
            g0=self.grid_kwh,
            floors=floors,
            charge_ok=self.charge_allowed(window),
            sale_days=self.sale_days,
            phase0=self.phase0,
            action_hours=self.action_inputs,
            shortfall_rate=self.shortfall_rate,
            full=full,
            grid=grid,
        )


def _solve_full(
    problem: _Problem, hours: Sequence[PlanHourInput], want: FullDemand, *, full_now: bool
) -> tuple[DpResult, FullWindow] | None:
    """Best plan with the periodic full charge (D-168); None when no window fits the horizon.

    Every window is a whole plan: what it costs to fill the battery by then, to keep the house
    off it and to have it full afterwards. A window PV fills anyway costs next to nothing.
    """
    starts = [h.start for h in hours]
    found = windows(starts, [h.fraction for h in hours], want, full_now=full_now)
    if not found:
        return None

    def score(window: FullWindow, result: DpResult) -> float:
        return result.objective + result.shortfall + late_cost(window, starts, want)

    found = shortlist(
        found, lambda w: score(w, problem.solve(w, COARSE)), starts, want, FULL_EXACT_WINDOWS
    )
    solved = [(w, problem.solve(w)) for w in found]
    window, _, best = pick([(w, score(w, r), r) for w, r in solved], starts, want)
    return best, window


def make_plan(  # noqa: PLR0913 - explicit inputs of a pure function
    now: datetime,
    soc_now: float | None,
    horizon: Sequence[PlanHourInput],
    next_buys: Sequence[float | None],
    settings: PlannerSettings,
    *,
    grid_kwh: float = 0.0,
    reserve: Sequence[int] | None = None,
    tz: tzinfo = UTC,
    sale_phase: int = 0,
    storm: bool = False,
    full: FullDemand | None = None,
) -> Plan | PlanError:
    """Plan the horizon; fail-closed on missing SOC, prices or consumption.

    ``next_buys`` are the BUY prices of the hours right after ``horizon`` (the next
    TERMINAL_WINDOWS days).
    ``grid_kwh`` is the estimated grid-origin energy in the battery now (never sold, D-085).
    ``reserve`` is a SOC floor per horizon hour (cheap-day reserve, D-086; 0 = none).
    Single-window arbitrage (D-088) splits the days in ``tz`` and starts from ``sale_phase``
    (today's window not yet / still / already used). ``storm``: ``reserve`` holds the storm
    reserve (D-146): urgent, charged at once and in any zone, also in single-window arbitrage
    (20.12 review: it waited for the cheap zone, 11 h under the reserve). ``full``: hold the
    battery full for some hours of this horizon, whichever cost least (D-168).
    """
    if soc_now is None or not 0 <= soc_now <= 100:
        return PlanError("soc_unknown")
    usable: list[PlanHourInput] = []
    for hour in horizon:
        if hour.buy is None or hour.load is None:
            break
        usable.append(hour)
    if not usable:
        return PlanError("no_prices" if horizon and horizon[0].buy is None else "no_consumption")
    strategy = params(settings.strategy, arbitrage=settings.arbitrage)
    pvs, notes = _pv_and_notes(usable, strategy.pv_quantile)
    if len(usable) < len(horizon):
        notes.insert(0, "horizon_truncated")
    inputs = [_inputs(h, settings, pv) for h, pv in zip(usable, pvs, strict=True)]
    # Grid charging and sales run with their own profiles' limits (D-156).
    action_inputs = {
        action: [_inputs(h, settings, pv, action) for h, pv in zip(usable, pvs, strict=True)]
        for action in (Action.GRID_CHARGE, Action.BATTERY_SELL)
    }
    battery = _battery(settings)
    # A horizon cut short (unknown data) ends early: its own later hours come next (D-153).
    after = [h.buy_eff for h in horizon[len(usable) :]]
    v_term = terminal_price([*after, *next_buys], [i.buy_eff for i in inputs], settings)
    e0 = settings.capacity_kwh * soc_now / 100
    reserve_soc = [
        max(r, settings.floor_soc) if r else 0
        for r in (list(reserve)[: len(usable)] if reserve else [0] * len(usable))
    ]
    reserve_soc += [0] * (len(usable) - len(reserve_soc))
    floors = [settings.capacity_kwh * r / 100 for r in reserve_soc]
    charge_ok: list[bool] | None = None
    sale_days: list[int] | None = None
    if strategy.single_window:
        # The cheapest zone of the whole horizon: a horizon cut short to peak hours would make
        # the peak the cheapest zone (D-157). A storm charges in any zone.
        charge_ok = cheapest_zone_hours(horizon)[: len(usable)]
        if storm:
            charge_ok = [True] * len(usable)
        sale_days = [h.start.astimezone(tz).date().toordinal() for h in usable]
        if any(h.zone is None for h in usable):
            notes.append("zone_unknown")
    problem = _Problem(
        e0=e0,
        inputs=inputs,
        action_inputs=action_inputs,
        battery=battery,
        allowed=strategy.allowed,
        v_term=v_term,
        min_sell_price=settings.min_sell_price,
        floors=floors,
        shortfall_rate=RESERVE_SHORTFALL_PLN_KWH if storm else CHEAP_DAY_SHORTFALL_PLN_KWH,
        track_origin=strategy.track_origin,
        grid_kwh=grid_kwh,
        charge_ok=charge_ok,
        sale_days=sale_days,
        phase0=sale_phase,
    )
    held = (
        _solve_full(problem, usable, full, full_now=soc_now >= FULL_SOC)
        if full is not None
        else None
    )
    best, window = held if held is not None else (problem.solve(), None)
    charge_ok = problem.charge_allowed(window)
    planned: list[PlannedHour] = []
    for t, (hour, step, hin) in enumerate(zip(usable, best.steps, inputs, strict=True)):
        reason, reason_params = _hour_reason(
            t, best.steps, usable, inputs, settings, reserve_soc, window
        )
        full_need = window is not None and window.needs(t)
        planned.append(
            PlannedHour(
                start=hour.start,
                action=step.action,
                level=step.level,
                soc_start=100 * step.e_start / settings.capacity_kwh,
                soc_end=100 * step.result.e_end / settings.capacity_kwh,
                buy=hin.buy,
                sell=hour.sell,
                sell_estimated=hour.sell_estimated,
                pv=hin.pv_kwh,
                load=hin.load_kwh,
                grid_import=step.result.grid_import,
                grid_export=step.result.grid_export,
                cost=step.result.cost,
                reason=reason,
                reason_params=reason_params,
                reserve_soc=100 if full_need else reserve_soc[t],
                grid_kwh=step.g_start,
                fraction=hour.fraction,
                buy_distribution=hour.buy_distribution,
                deposit_value=hour.deposit_value,
                charge_ok=charge_ok[t] if charge_ok is not None else True,
                full_need=full_need,
            )
        )
    if any(r and h.soc_end < r - RESERVE_AT_PP for r, h in zip(reserve_soc, planned, strict=True)):
        notes.append("reserve_incomplete")
    if full is not None:
        short = window is None or any(
            h.full_need and h.soc_end < 100 - FULL_SHORT_PP for h in planned
        )
        notes.append("full_charge_incomplete" if short else "full_charge")
    return Plan(
        created=now,
        strategy=settings.strategy,
        arbitrage=settings.arbitrage,
        hours=tuple(planned),
        cost=best.cost,
        terminal_value=best.terminal_value,
        notes=tuple(notes),
        v_term=v_term,
        full_window=(
            (usable[window.first].start, usable[window.end - 1].start + timedelta(hours=1))
            if window is not None
            else None
        ),
    )


# ── plan -> 24 h schedule ──────────────────────────────────────────────


def _clamp_soc(value: float, settings: PlannerSettings) -> int:
    return min(100, max(settings.soc_min, int(value)))


def hour_setting(hour: PlannedHour, profiles: Profiles, settings: PlannerSettings) -> HourSetting:
    """Return the schedule hour that makes the inverter do what the plan wants (D-060).

    On cheap days the reserve raises the floor (the slot SOC), so the house runs on the grid
    while the battery waits at the reserve (D-086).

    A sale gets the Sell profile's full export limit: the stop SOC sets how much it sells (D-135,
    D-156: the profile's limit, never more than the user set there). A stop at
    the slot SOC is left out: the inverter keeps the floor itself, and the runtime would switch
    to normal work at once, charging the battery with the PV the plan exports (D-136). With the
    plan's level as the limit, a house using less than forecast left the sale short and the
    absolute stops carried the gap to the end (25.11: 81 % instead of 75 % at 15:00).

    An hour of the periodic full charge (D-168) keeps the grid topping the battery up at the
    profile's full current: the last percents take longer than the model thinks. With a PV
    surplus planned the PV does it.
    """
    floor = max(settings.floor_soc, hour.reserve_soc)
    top_up = (
        hour.full_need
        and (hour.action is Action.GRID_CHARGE or hour.soc_start >= FULL_SOC)
        and hour.pv <= hour.load
        and settings.max_grid_charge_kw > 0
    )
    if hour.action is Action.GRID_CHARGE or top_up:
        # The level is a share of the profile's current: float error must not round it up
        # past the profile (3 A at 45.2 V gave 4 A).
        level = 1.0 if top_up else hour.level
        amps = math.ceil(level * settings.max_grid_charge_kw * 1000 / settings.voltage_v - 1e-6)
        return replace(
            profiles.charge,
            tou_soc=100 if top_up else _clamp_soc(math.ceil(hour.soc_end - 1e-6), settings),
            grid_charge=True,
            grid_charge_current_a=float(amps),
        )
    if hour.action is Action.BATTERY_SELL:
        stop = max(floor, _clamp_soc(_sell_stop(hour.soc_end, settings), settings))
        return replace(
            profiles.sell,
            tou_soc=floor,
            sell_stop_soc=stop if stop > floor else None,
            min_sell_price=settings.min_sell_price,
        )
    tou = floor
    if hour.action is Action.HOLD:
        tou = max(floor, _clamp_soc(math.ceil(hour.soc_start - 1e-6), settings))
    return replace(
        profiles.normal,
        tou_soc=tou,
        pv_export=PvExport.BY_PRICE,
        min_sell_price=settings.min_export_price,
    )


def _sell_stop(soc_end: float, settings: PlannerSettings) -> int:
    """SOC the sale stops at: rounded up without arbitrage, so grid energy stays (D-087)."""
    if settings.arbitrage is not ArbitrageMode.OFF:
        return math.floor(soc_end)
    return math.ceil(soc_end - 1e-6)


def plan_schedule(
    plan: Plan, profiles: Profiles, settings: PlannerSettings, tz: tzinfo
) -> DaySchedule:
    """Build the daily template for the next 24 h (each local hour: its first planned hour).

    On the 25-hour day (back to winter time) the first 24 plan hours repeat one local hour and
    miss the last one: the plan's next hour fills it.
    """
    hours: list[HourSetting | None] = [None] * HOURS_PER_DAY
    for planned in plan.hours:
        local = planned.start.astimezone(tz).hour
        if hours[local] is None:
            hours[local] = hour_setting(planned, profiles, settings)
        if all(h is not None for h in hours):
            break
    normal = replace(profiles.normal, tou_soc=settings.floor_soc)
    return DaySchedule(tuple(h if h is not None else normal for h in hours))


@dataclass(frozen=True, slots=True)
class ScheduleRun:
    """A schedule replayed over the plan's hours."""

    cost: float  # PLN over the plan's horizon, minus the energy left (valued like the DP)
    grid_sold_kwh: float  # grid-origin energy it would sell (only counted without arbitrage)
    penalty: float = 0.0  # sale margin on battery energy sold (D-130): planning only, not money
    # SOC (%) at the start of each plan hour as the inverter would follow the schedule (D-150):
    # what AUTO expects to read, unlike the planner's own path before slot fitting.
    soc_path: tuple[float, ...] = ()
    soc_end: float = 0.0  # SOC (%) at the end of the last plan hour
    # Reserve the schedule misses, summed over hours (kWh x h): below the reserve where the plan
    # reached it, below the plan's SOC where the plan itself fell short of it (D-152).
    reserve_short_kwh: float = 0.0
    # Largest gap (SOC points) at an hour's end below what the reserve asked of the plan.
    reserve_short_pp: float = 0.0
    # Largest gap (SOC points) below the plan while it holds the battery full (D-168), within
    # the first day: the template cannot hold a window further away yet.
    full_short_pp: float = 0.0


def grid_sale_tolerance(settings: PlannerSettings) -> float:
    """Grid energy (kWh) a replayed schedule may sell before it counts as selling it (D-087)."""
    return settings.capacity_kwh * GRID_SALE_TOLERANCE_PP / 100


def schedule_cost(
    schedule: DaySchedule,
    plan: Plan,
    settings: PlannerSettings,
    tz: tzinfo,
    v_term: float = 0.0,
) -> ScheduleRun:
    """Replay ``schedule`` over the plan's horizon: cost and grid energy it would sell.

    The whole horizon, the 24 h template repeating like in the inverter (D-127): over the first
    24 hours only, energy left at the end (valued at the next cheap price) made a night charge
    for tomorrow's peak look free, so fitting into 6 programs dropped it (18.11).
    The inverter does not know where the energy came from, so a sale runs to the slot's stop
    SOC. Without arbitrage the grid energy it takes is counted (D-087), starting from the plan's
    estimate of the grid energy in the battery now (D-085).

    Each hour runs like in the inverter (``slot.slot_run``, shared with the Manual estimate,
    D-154): no sale below the hour's threshold or at an unknown price, a charging slot above
    its target covers the house, and the limits are the hour's own.
    """
    battery = _battery(settings)
    first = plan.hours[0] if plan.hours else None
    e = settings.capacity_kwh * (first.soc_start if first else 0) / 100
    track = settings.arbitrage is ArbitrageMode.OFF
    g = first.grid_kwh if first is not None and track else 0.0
    total = 0.0
    grid_sold = 0.0
    penalty = 0.0
    short_kwh = 0.0
    short_pp = 0.0
    full_pp = 0.0
    first_day = first.start + timedelta(hours=HOURS_PER_DAY) if first is not None else None
    socs: list[float] = []
    for planned in plan.hours:
        socs.append(_pct(e, settings))
        setting = schedule.hours[planned.start.astimezone(tz).hour]
        run = slot_run(e, setting, planned.sell, capacity_kwh=settings.capacity_kwh)
        flows = HourFlows(
            pv_kwh=planned.pv,  # already the part of the hour planned (D-126)
            load_kwh=planned.load,
            buy=planned.buy,
            sell=planned.sell,
            buy_distribution=planned.buy_distribution or 0.0,
            deposit=planned.deposit_value,
        )
        hin = slot_inputs(
            setting,
            run,
            flows,
            fraction=planned.fraction,
            voltage_v=settings.voltage_v,
            slot_power_w=settings.slot_power_w,
        )
        floor = run.floor_kwh
        result = simulate_hour(
            e, run.action, 1.0, hin, battery, floor_kwh=floor, target_kwh=run.target_kwh
        )
        if track:
            g, sold = origin_after(e, g, result, battery, floor)
            grid_sold += sold
        total += result.cost
        penalty += result.penalty
        e = result.e_end
        if planned.full_need and first_day is not None and planned.start >= first_day:
            continue
        if planned.reserve_soc:
            wanted = min(float(planned.reserve_soc), planned.soc_end)
            gap = wanted - _pct(e, settings)
            if gap > 0:
                short_kwh += settings.capacity_kwh * gap / 100
                if planned.full_need:
                    full_pp = max(full_pp, gap)
                else:
                    short_pp = max(short_pp, gap)
    return ScheduleRun(
        total - v_term * e,
        grid_sold,
        penalty,
        tuple(socs),
        soc_end=_pct(e, settings),
        reserve_short_kwh=short_kwh,
        reserve_short_pp=short_pp,
        full_short_pp=full_pp,
    )


def _pct(e_kwh: float, settings: PlannerSettings) -> float:
    return 100 * e_kwh / settings.capacity_kwh if settings.capacity_kwh > 0 else 0.0


@dataclass(frozen=True, slots=True)
class FittedSchedule:
    """A schedule that fits the slots, and what fitting it cost."""

    schedule: DaySchedule
    merges: int
    loss_pln: float
    # Hours of the first day where the schedule allows grid charging the plan may not use.
    forbidden_charge: int = 0


def forbidden_charge_hours(schedule: DaySchedule, plan: Plan, tz: tzinfo) -> int:
    """Hours of the plan's first 24 where ``schedule`` allows grid charging the plan forbids.

    Single-window arbitrage charges only in the cheapest zone (D-088). A merged slot that
    carries a charging setting into the expensive zone charges there as soon as the SOC is
    below its target, even when the replay starts at the target and shows no cost (D-155).
    Only the first day counts: later hours repeat the template and are replanned before then.
    """
    if not plan.hours:
        return 0
    end = plan.hours[0].start + timedelta(hours=HOURS_PER_DAY)
    return sum(
        1
        for planned in plan.hours
        if planned.start < end
        and not planned.charge_ok
        and schedule.hours[planned.start.astimezone(tz).hour].grid_charge
    )


def merge_candidates(schedule: DaySchedule) -> list[DaySchedule]:
    """Every merge of two neighbouring ranges: one range takes its neighbour's hour setting.

    The donor is the neighbour's hour at the border: the range after gives its first hour, the
    range before its last. A range may mix Sell and Normal hours of one slot SOC, so its far end
    is not what borders the target (D-154).
    """
    ranges = hour_ranges(schedule)
    candidates: list[DaySchedule] = []
    for i, rng in enumerate(ranges):
        other = ranges[(i + 1) % len(ranges)]
        for target, border in ((rng, other.start_min // 60), (other, rng.end_min // 60 - 1)):
            donor = schedule.hours[border % HOURS_PER_DAY]
            hours = list(schedule.hours)
            for minute in range(target.start_min, target.end_min, 60):
                hours[(minute // 60) % HOURS_PER_DAY] = donor
            candidates.append(DaySchedule(tuple(hours)))
    return candidates


def fit_slots(  # noqa: PLR0913 - pure, explicit inputs
    schedule: DaySchedule,
    plan: Plan,
    *,
    settings: PlannerSettings,
    tz: tzinfo,
    installation: Installation,
    limits: Limits,
    capabilities: Capabilities,
    v_term: float = 0.0,
) -> FittedSchedule | None:
    """Merge neighbouring ranges, cheapest first, until the program fits (04).

    Merging copies the neighbour's hour setting over a range; the candidate that raises the
    simulated cost least wins, a sale of grid energy (D-087) and a missed reserve (D-152)
    counting as a cost. Before any cost, the fewest hours with grid charging the plan forbids
    (D-155): a strategy rule, not a price. ``None`` when it cannot be made to fit.
    """
    base_cost = schedule_cost(schedule, plan, settings, tz, v_term).cost
    current = schedule
    for merges in range(MAX_MERGES + 1):
        compiled = compile_tou(
            current, installation=installation, limits=limits, capabilities=capabilities
        )
        if compiled.ok:
            loss = schedule_cost(current, plan, settings, tz, v_term).cost - base_cost
            forbidden = forbidden_charge_hours(current, plan, tz)
            return FittedSchedule(current, merges, max(0.0, loss), forbidden)
        if any(issue.code != "too_many_ranges" for issue in compiled.issues):
            return None  # a value problem merging cannot fix
        ranges = hour_ranges(current)
        if len(ranges) <= 1:
            return None
        best: tuple[int, float, DaySchedule] | None = None
        for candidate in merge_candidates(current):
            forbidden = forbidden_charge_hours(candidate, plan, tz)
            if best is not None and forbidden > best[0]:
                continue  # breaks a rule a kept candidate does not: no need to price it
            run = schedule_cost(candidate, plan, settings, tz, v_term)
            cost = (
                run.cost
                + GRID_SALE_PENALTY_PLN_KWH * run.grid_sold_kwh
                + RESERVE_SHORT_PENALTY_PLN_KWH * run.reserve_short_kwh
                + run.penalty
            )
            if best is None or forbidden < best[0] or cost < best[1] - 1e-9:
                best = (forbidden, cost, candidate)
        assert best is not None
        current = best[2]
    return None
