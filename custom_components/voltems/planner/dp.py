"""Dynamic programming over the stored energy (04, D-003, D-085).

State: energy in the battery on a 0.1 kWh grid and, when ``track_origin`` is on, the part of it
that came from the grid (0.5 kWh grid). Grid energy is never sold: the house draws grid energy
from the battery first (D-085), and a battery sale may only take the rest above
the floor. With arbitrage on (or without selling at all) the second dimension is not needed.

Backward induction gives the cost-to-go of every state; the forward pass then follows the exact
(off-grid) state, choosing the best action with bilinear interpolation of the cost-to-go. Ties
are broken towards doing nothing: a tiny penalty on interventions keeps the plan calm (e.g. no
pointless night charging before a cheap weekend, D-071).

Single-window arbitrage (D-088) uses the second dimension for the phase of the day's sale
window instead: before it, in it, after it. A sale may only start before the window or continue
in it; the phase resets at local midnight.

Every hour is simulated for the whole state grid at once with numpy (the same physics as
``simulate.simulate_hour``, checked by a property test), so two days plan in well under a second.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

import numpy as np
import numpy.typing as npt

from .simulate import Action, Battery, HourInputs, HourResult

type Array = npt.NDArray[np.float64]

STEP_KWH: Final = 0.1
G_STEP_KWH: Final = 0.5
# Grid-origin nodes per battery beyond 40 kWh: the origin grid grows with the square of the
# capacity (100 kWh: 1.3 s and about 80 MB per plan on a Mac, 5-10x slower on a Raspberry Pi,
# 20.12 review). Up to 40 kWh the step stays 0.5 kWh.
MAX_G_NODES: Final = 80


@dataclass(frozen=True, slots=True)
class Grid:
    """Resolution of the state grid; the forward pass follows the exact state on any of them."""

    e_step: float = STEP_KWH
    g_step: float | None = None  # None = ``origin_step`` of the battery


# Compares many variants of one plan quickly (D-168); never the grid of a plan that is used.
COARSE: Final = Grid(e_step=0.5, g_step=3.0)


def origin_step(capacity_kwh: float) -> float:
    """Step of the grid-origin grid (kWh) for a battery of ``capacity_kwh``."""
    return max(G_STEP_KWH, capacity_kwh / MAX_G_NODES)


LEVELS: Final = (0.25, 0.5, 0.75, 1.0)
# PLN per kWh and hour below a raised floor: the DP charges in time instead, and if it cannot
# (charging power, cheap hours) it gets as close as possible. The storm reserve (D-146) is
# urgent; the cheap-day reserve (D-086) is not worth a peak-price purchase: 20.12 review, G12w
# Friday, 3 kW: the DP bought 20:00-21:00 at the peak price to be ready at midnight, while the
# cheap zone started at 21:00 and Saturday is cheap all day. Below the zone spread, it charges
# in the cheap hours and reaches the reserve an hour or two late instead.
RESERVE_SHORTFALL_PLN_KWH: Final = 5.0
CHEAP_DAY_SHORTFALL_PLN_KWH: Final = 0.30
# PLN: a hold must beat normal work by more than this, else the hour stays normal. Near-ties
# (live 9.11: 2.3 grosz)
# made the plan flip between hold and normal work hour by hour, and every hold hour has its own
# slot SOC, i.e. its own ToU range (D-103).
HOLD_MARGIN_PLN: Final = 0.10
# PLN; only decides between (almost) equally good options.
INTERVENTION_PENALTY: Final = {
    Action.SELF_USE: 0.0,
    Action.HOLD: 0.0005,
    Action.GRID_CHARGE: 0.001,
    Action.BATTERY_SELL: 0.001,
}


@dataclass(frozen=True, slots=True)
class Step:
    """The chosen action of one hour and its simulated outcome."""

    action: Action
    level: float
    e_start: float
    result: HourResult
    g_start: float = 0.0  # grid-origin energy at the start of the hour (track_origin)


@dataclass(frozen=True, slots=True)
class DpResult:
    """Optimal plan."""

    steps: tuple[Step, ...]
    cost: float  # operating cost of the horizon (PLN), without the terminal value
    terminal_value: float  # value of the energy left at the end (PLN)
    penalty: float = 0.0  # sale margin on battery energy sold (D-130): planning only, not money
    shortfall: float = 0.0  # price of the energy missing below raised floors: planning only

    @property
    def objective(self) -> float:
        """What the DP minimised, apart from missed floors (``shortfall``)."""
        return self.cost + self.penalty - self.terminal_value


@dataclass(frozen=True, slots=True)
class Batch:
    """One hour simulated for many states at once (arrays broadcast over e and g)."""

    e_end: Array
    g_end: Array
    grid_import: Array
    grid_export: Array
    taken: Array  # energy taken out of the battery (wear)
    cost: Array
    to_load: Array  # battery energy delivered to the house
    grid_charge: Array  # drawn from the grid to charge the battery
    penalty: Array  # planning penalty, not money: sale margin on battery energy sold (D-130)

    @property
    def objective(self) -> Array:
        """What the DP minimises: money plus the penalty."""
        result: Array = self.cost + self.penalty
        return result


def _options(allowed: frozenset[Action]) -> list[tuple[Action, float]]:
    options: list[tuple[Action, float]] = []
    for action in (Action.SELF_USE, Action.HOLD, Action.GRID_CHARGE, Action.BATTERY_SELL):
        if action not in allowed:
            continue
        if action in (Action.GRID_CHARGE, Action.BATTERY_SELL):
            options.extend((action, level) for level in LEVELS)
        else:
            options.append((action, 1.0))
    return options


def simulate_batch(  # noqa: PLR0913, PLR0917 - one pure function with every knob explicit
    e: Array,
    g: Array,
    action: Action,
    level: float,
    inputs: HourInputs,
    battery: Battery,
    *,
    floor_kwh: float = 0.0,
    track_origin: bool = False,
) -> Batch:
    """Vectorised ``simulate_hour`` (+ grid-origin bookkeeping) for states ``e`` x ``g``.

    ``e`` has shape (n, 1) and ``g`` (1, m) (or anything broadcasting). ``floor_kwh`` raises the
    battery floor for this hour (per-hour reserve); HOLD uses the current energy as its floor.
    With ``track_origin`` a sale may only take the non-grid energy above the floor.
    """
    eff_c, eff_d = battery.eff_charge, battery.eff_discharge
    floor: Array | float = max(battery.floor_kwh, floor_kwh)
    if action is Action.HOLD:
        floor = np.maximum(floor, e)
    room = np.maximum(0.0, battery.max_kwh - e)
    net = inputs.pv_kwh - inputs.load_kwh
    surplus, deficit = max(net, 0.0), max(-net, 0.0)

    pv_charge: Array | float = 0.0
    if action is not Action.BATTERY_SELL:
        pv_charge = np.minimum(np.minimum(surplus, inputs.max_charge_kwh), room / eff_c)
    stored = pv_charge * eff_c
    surplus_left = surplus - pv_charge

    grid_charge: Array | float = 0.0
    if action is Action.GRID_CHARGE:
        headroom = np.minimum(
            inputs.max_charge_kwh - pv_charge,
            np.maximum(0.0, battery.max_kwh - e - stored) / eff_c,
        )
        grid_charge = np.maximum(0.0, np.minimum(level * inputs.max_grid_charge_kwh, headroom))
        stored = stored + grid_charge * eff_c

    available = np.maximum(0.0, e - floor) * eff_d
    to_load: Array | float = 0.0
    battery_export: Array | float = 0.0
    if action in (Action.SELF_USE, Action.HOLD):
        to_load = np.minimum(np.minimum(deficit, available), inputs.max_discharge_kwh)
    elif action is Action.BATTERY_SELL:
        to_load = np.minimum(np.minimum(deficit, available), inputs.max_discharge_kwh)
        left = np.minimum(available - to_load, inputs.max_discharge_kwh - to_load)
        export_room = max(0.0, inputs.max_export_kwh - surplus)
        battery_export = np.maximum(
            0.0, np.minimum(np.minimum(level * inputs.max_export_kwh, left), export_room)
        )
        if track_origin:
            # The house took grid energy first; only the rest above the floor may be sold.
            after_load = e - to_load / eff_d
            g_left = np.maximum(0.0, g - to_load / eff_d)
            sellable = np.maximum(0.0, after_load - np.maximum(g_left, floor)) * eff_d
            battery_export = np.minimum(battery_export, sellable)

    discharge_out = to_load + battery_export
    taken = discharge_out / eff_d
    e_end = np.minimum(battery.max_kwh, np.maximum(0.0, e + stored - taken))

    grid_import = deficit - to_load + grid_charge
    pv_export = np.minimum(surplus_left, np.maximum(0.0, inputs.max_export_kwh - battery_export))
    if not inputs.export_allowed and action is not Action.BATTERY_SELL:
        pv_export = pv_export * 0.0  # curtailed: exporting below the threshold is not wanted
    grid_export = pv_export + battery_export
    net_import = grid_import - grid_export
    price = np.where(net_import >= 0, inputs.buy_eff, inputs.sell_eff)
    cost = net_import * price + battery.wear_pln_kwh * taken
    penalty = battery.sell_margin_pln_kwh * battery_export

    g_end = np.minimum(
        np.maximum(0.0, g - to_load / eff_d) + grid_charge * eff_c,
        e_end,
    )
    shape = np.broadcast_shapes(np.shape(e), np.shape(g))

    def full(x: Array | float) -> Array:
        return np.broadcast_to(np.asarray(x, dtype=np.float64), shape)

    return Batch(
        full(e_end),
        full(g_end),
        full(np.maximum(grid_import, 0.0)),
        full(grid_export),
        full(taken),
        full(cost),
        full(to_load),
        full(grid_charge),
        full(penalty),
    )


def _interp(
    table: Array, e: Array, g: Array, g_step: float = G_STEP_KWH, e_step: float = STEP_KWH
) -> Array:
    """Bilinear interpolation of ``table[e_index, g_index]``.

    A row's grid-origin nodes stop at its own energy (``g <= e``): in the row of 6.2 kWh the
    node after 6.0 holds g = 6.2, not 6.5. The weight between two nodes uses their real
    positions (17.12 review: 6.2 was weighed as 0.4 of the way to 6.5, mixing in the 6.0 node).
    """
    ne, ng = table.shape
    xe = np.clip(e / e_step, 0, ne - 1)
    i = np.minimum(np.floor(xe).astype(np.intp), ne - 1)
    j = np.minimum(i + 1, ne - 1)
    fe = xe - i
    if ng == 1:
        flat: Array = table[i, 0] * (1 - fe) + table[j, 0] * fe
        return flat
    xg = np.clip(g / g_step, 0, ng - 1)
    k = np.minimum(np.floor(xg).astype(np.intp), ng - 1)
    m = np.minimum(k + 1, ng - 1)

    def weight(row: npt.NDArray[np.intp]) -> Array:
        cap = row * e_step  # the row's energy: no node holds more grid energy than that
        lower = np.minimum(k * g_step, cap)
        upper = np.minimum(m * g_step, cap)
        span = upper - lower
        safe = np.where(span > 1e-9, span, 1.0)
        w: Array = np.where(span > 1e-9, np.clip((np.minimum(g, cap) - lower) / safe, 0, 1), 0.0)
        return w

    wi, wj = weight(i), weight(j)
    low = table[i, k] * (1 - wi) + table[i, m] * wi
    high = table[j, k] * (1 - wj) + table[j, m] * wj
    result: Array = low * (1 - fe) + high * fe
    return result


def _sell_ok(inputs: HourInputs, min_sell_price: float) -> bool:
    """Tell whether the battery may sell: SELL above zero and at least the sale threshold.

    Not the PV export threshold of normal work (D-157): the runtime's Sell hour checks only its
    own threshold. An unknown price is 0 in the inputs, so it never sells.
    """
    return inputs.sell > 0 and inputs.sell >= min_sell_price


# Phases of the single sale window of a day (D-088).
BEFORE_WINDOW: Final = 0
IN_WINDOW: Final = 1
AFTER_WINDOW: Final = 2
PHASES: Final = 3


def next_phase(phase: int, action: Action, *, new_day: bool) -> int | None:
    """Phase after an hour of ``action``; None when the action is not allowed (a 2nd window)."""
    if action is Action.BATTERY_SELL:
        if phase == AFTER_WINDOW:
            return None
        after = IN_WINDOW
    else:
        after = AFTER_WINDOW if phase == IN_WINDOW else phase
    return BEFORE_WINDOW if new_day else after


def _energy_axis(battery: Battery, e_step: float) -> Array:
    """Energy nodes (n, 1) from empty to full: multiples of ``e_step`` up to the capacity."""
    n = round(battery.max_kwh / e_step) + 1
    axis: Array = np.minimum(np.arange(n) * e_step, battery.max_kwh)[:, None]
    return axis


def _rates(hours: int, rate: float, full: Sequence[bool] | None) -> list[float]:
    """Shortfall price per hour: an hour that must end full is urgent (D-168)."""
    if full is None:
        return [rate] * hours
    return [RESERVE_SHORTFALL_PLN_KWH if f else rate for f in full]


def _hour_options(
    options: Sequence[tuple[Action, float]], sell_ok: bool, charge_ok: bool
) -> list[tuple[Action, float]]:
    return [
        (action, level)
        for action, level in options
        if (action is not Action.BATTERY_SELL or sell_ok)
        and (action is not Action.GRID_CHARGE or charge_ok)
    ]


type ActionHours = Mapping[Action, Sequence[HourInputs]]


def _hour_inputs(
    hours: Sequence[HourInputs], action_hours: ActionHours | None, t: int, action: Action
) -> HourInputs:
    """Hour ``t``'s inputs for ``action``: its own profile's limits when given (D-156)."""
    if action_hours is not None and action in action_hours:
        return action_hours[action][t]
    return hours[t]


def _shortfall(floor: float, battery: Battery, e_end: Array, rate: float) -> Array | float:
    if floor > battery.floor_kwh:
        return rate * np.maximum(0.0, floor - e_end)
    return 0.0


_FINE: Final = Grid()


def optimize(  # noqa: PLR0913 - explicit inputs of a pure function
    e0: float,
    hours: Sequence[HourInputs],
    battery: Battery,
    *,
    allowed: frozenset[Action],
    v_term: float,
    min_sell_price: float,
    track_origin: bool = False,
    floors: Sequence[float] | None = None,
    g0: float = 0.0,
    charge_ok: Sequence[bool] | None = None,
    sale_days: Sequence[int] | None = None,
    phase0: int = BEFORE_WINDOW,
    action_hours: ActionHours | None = None,
    shortfall_rate: float = RESERVE_SHORTFALL_PLN_KWH,
    full: Sequence[bool] | None = None,
    grid: Grid = _FINE,
) -> DpResult:
    """Cheapest plan for ``hours`` starting with ``e0`` kWh, ``g0`` of them from the grid.

    Battery selling is only considered in hours whose SELL price reaches ``min_sell_price``.
    ``track_origin`` forbids selling grid energy (arbitrage off). ``floors`` raise the floor
    per hour (kWh, e.g. a reserve on cheap days). ``charge_ok`` limits grid charging to some
    hours. ``sale_days`` (a local day key per hour) allows one sale window per day, starting
    from ``phase0`` (D-088). ``action_hours`` replaces ``hours`` for some actions (grid charging
    and sales with their own profiles' power limits, D-156); prices, PV and load are the same.
    ``shortfall_rate`` prices every kWh below a raised floor at an hour's end (PLN/kWh).
    ``full`` marks hours that must end with a full battery (their floor is the capacity, D-168):
    missing it is urgent, and the battery does not sell (selling first would not refill it).
    """
    hour_floors = list(floors) if floors is not None else [0.0] * len(hours)
    charge = list(charge_ok) if charge_ok is not None else [True] * len(hours)
    rates = _rates(len(hours), shortfall_rate, full)
    sell_ok = [
        _sell_ok(h, min_sell_price) and not (full is not None and full[t])
        for t, h in enumerate(hours)
    ]
    if sale_days is not None and Action.BATTERY_SELL in allowed:
        return _optimize_window(
            e0,
            hours,
            battery,
            options=_options(allowed),
            v_term=v_term,
            sell_ok=sell_ok,
            floors=hour_floors,
            charge_ok=charge,
            days=list(sale_days),
            phase0=phase0,
            action_hours=action_hours,
            rates=rates,
            e_step=grid.e_step,
        )
    e_step = grid.e_step
    e_axis = _energy_axis(battery, e_step)
    ne = len(e_axis)
    track = track_origin and Action.BATTERY_SELL in allowed and Action.GRID_CHARGE in allowed
    g_step = grid.g_step if grid.g_step is not None else origin_step(battery.max_kwh)
    ng = int(battery.max_kwh // g_step) + 1 if track else 1
    g_axis = (np.arange(ng) * g_step)[None, :]
    g_state = np.minimum(g_axis, e_axis)  # g <= e
    options = _options(allowed)

    future: Array = np.broadcast_to(-v_term * e_axis, (ne, ng)).copy()
    tables: list[Array] = [future]
    for t in reversed(range(len(hours))):
        floor = hour_floors[t]
        best = np.full((ne, ng), np.inf)
        for action, level in _hour_options(options, sell_ok[t], charge[t]):
            hin = _hour_inputs(hours, action_hours, t, action)
            res = simulate_batch(
                e_axis, g_state, action, level, hin, battery, floor_kwh=floor, track_origin=track
            )
            value = (
                res.objective
                + INTERVENTION_PENALTY[action]
                + _interp(future, res.e_end, res.g_end, g_step, e_step)
            )
            best = np.minimum(best, value + _shortfall(floor, battery, res.e_end, rates[t]))
        tables.append(best)
        future = best
    tables.reverse()  # tables[t] = cost-to-go before hour t

    steps: list[Step] = []
    e = min(max(e0, 0.0), battery.max_kwh)
    g = min(max(g0, 0.0), e) if track else 0.0
    cost = 0.0
    penalty = 0.0
    shortfall = 0.0
    for t, floor in enumerate(hour_floors):
        candidates: list[tuple[float, Action, float, Batch]] = []
        e_arr: Array = np.array([[e]])
        g_arr: Array = np.array([[g]])
        for action, level in _hour_options(options, sell_ok[t], charge[t]):
            hin = _hour_inputs(hours, action_hours, t, action)
            res = simulate_batch(
                e_arr, g_arr, action, level, hin, battery, floor_kwh=floor, track_origin=track
            )
            score = float(
                (
                    res.objective
                    + INTERVENTION_PENALTY[action]
                    + _interp(tables[t + 1], res.e_end, res.g_end, g_step, e_step)
                    + _shortfall(floor, battery, res.e_end, rates[t])
                )[0, 0]
            )
            candidates.append((score, action, level, res))
        _, action, level, res = _pick(candidates)  # SELF_USE is always allowed
        result = _hour_result(res)
        steps.append(Step(action, level, e, result, g))
        cost += result.cost
        penalty += result.penalty
        shortfall += float(np.sum(_shortfall(floor, battery, res.e_end, rates[t])))
        e, g = result.e_end, float(res.g_end[0, 0]) if track else 0.0
    return DpResult(tuple(steps), cost, v_term * e, penalty, shortfall)


def _pick[T](
    candidates: Sequence[tuple[float, Action, float, T]],
) -> tuple[float, Action, float, T]:
    """Pick the best candidate; a hold only when normal work is worse by more than the margin."""
    best = min(candidates, key=lambda c: c[0])
    if best[1] is Action.HOLD:
        normal = next((c for c in candidates if c[1] is Action.SELF_USE), None)
        if normal is not None and normal[0] <= best[0] + HOLD_MARGIN_PLN:
            return normal
    return best


def _hour_result(res: Batch) -> HourResult:
    return HourResult(
        e_end=float(res.e_end[0, 0]),
        grid_import=float(res.grid_import[0, 0]),
        grid_export=float(res.grid_export[0, 0]),
        discharge=float(res.taken[0, 0]),
        cost=float(res.cost[0, 0]),
        to_load=float(res.to_load[0, 0]),
        grid_charge=float(res.grid_charge[0, 0]),
        penalty=float(res.penalty[0, 0]),
    )


def _optimize_window(  # noqa: PLR0913 - explicit inputs of a pure function
    e0: float,
    hours: Sequence[HourInputs],
    battery: Battery,
    *,
    options: Sequence[tuple[Action, float]],
    v_term: float,
    sell_ok: Sequence[bool],
    floors: Sequence[float],
    charge_ok: Sequence[bool],
    days: Sequence[int],
    phase0: int,
    rates: Sequence[float],
    action_hours: ActionHours | None = None,
    e_step: float = STEP_KWH,
) -> DpResult:
    """``optimize`` with one battery sale window per local day (single-window arbitrage, D-088).

    The second state dimension is the phase of the window; grid energy is not tracked (it may
    be sold). Physics does not depend on the phase, so each action is simulated once per hour.
    """
    e_axis = _energy_axis(battery, e_step)
    ne = len(e_axis)
    zero: Array = np.zeros((1, 1))
    n = len(hours)

    def new_day(t: int) -> bool:  # entering hour t + 1 starts another local day
        return t + 1 < n and days[t + 1] != days[t]

    future: Array = np.broadcast_to(-v_term * e_axis, (ne, PHASES)).copy()
    tables: list[Array] = [future]
    for t in reversed(range(n)):
        floor = floors[t]
        best = np.full((ne, PHASES), np.inf)
        for action, level in _hour_options(options, sell_ok[t], charge_ok[t]):
            hin = _hour_inputs(hours, action_hours, t, action)
            res = simulate_batch(e_axis, zero, action, level, hin, battery, floor_kwh=floor)
            base = (
                res.objective
                + INTERVENTION_PENALTY[action]
                + _shortfall(floor, battery, res.e_end, rates[t])
            )
            for phase in range(PHASES):
                after = next_phase(phase, action, new_day=new_day(t))
                if after is None:
                    continue
                value = base + _interp(
                    future[:, after : after + 1], res.e_end, res.g_end, e_step=e_step
                )
                best[:, phase] = np.minimum(best[:, phase], value[:, 0])
        tables.append(best)
        future = best
    tables.reverse()

    steps: list[Step] = []
    e = min(max(e0, 0.0), battery.max_kwh)
    phase = phase0
    cost = 0.0
    penalty = 0.0
    shortfall = 0.0
    for t, floor in enumerate(floors):
        candidates: list[tuple[float, Action, float, tuple[Batch, int]]] = []
        for action, level in _hour_options(options, sell_ok[t], charge_ok[t]):
            after = next_phase(phase, action, new_day=new_day(t))
            if after is None:
                continue
            hin = _hour_inputs(hours, action_hours, t, action)
            res = simulate_batch(
                np.array([[e]]), zero, action, level, hin, battery, floor_kwh=floor
            )
            table = tables[t + 1][:, after : after + 1]
            score = float(
                (
                    res.objective
                    + INTERVENTION_PENALTY[action]
                    + _interp(table, res.e_end, res.g_end, e_step=e_step)
                    + _shortfall(floor, battery, res.e_end, rates[t])
                )[0, 0]
            )
            candidates.append((score, action, level, (res, after)))
        _, action, level, (res, phase) = _pick(candidates)
        result = _hour_result(res)
        steps.append(Step(action, level, e, result))
        cost += result.cost
        penalty += result.penalty
        shortfall += float(np.sum(_shortfall(floor, battery, res.e_end, rates[t])))
        e = result.e_end
    return DpResult(tuple(steps), cost, v_term * e, penalty, shortfall)
