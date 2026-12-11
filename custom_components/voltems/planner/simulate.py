"""One hour of the energy balance under a battery action (pure, used by DP and plan scoring).

Energy in kWh, prices in PLN/kWh. ``E`` is the energy stored in the battery (0..capacity).
Grid import and export inside one hour are netted before pricing (hourly balancing, D-041).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from .deposit import effective_buy, effective_sell

EPS: Final = 1e-9
# Measured on the reference installation (D-130, nights 15-19.11): grid AC -> SOC energy while
# charging 0.90 (AC->DC 0.967, then about 32.3 kWh DC per 100 % SOC of a 30 kWh battery);
# SOC energy -> AC while discharging 0.955. The charge power limit stays current x voltage:
# the real current (0.97 of the setting) and the AC/DC loss cancel out on the grid side.
EFF_CHARGE: Final = 0.90
EFF_DISCHARGE: Final = 0.95


class Action(StrEnum):
    """What the battery does in an hour (internal to the planner, D-060 maps it to modes)."""

    SELF_USE = "self_use"  # PV first, battery covers deficits down to the floor
    HOLD = "hold"  # no discharge, PV surplus may still charge
    GRID_CHARGE = "grid_charge"  # charge from the grid (plus PV), no discharge
    BATTERY_SELL = "battery_sell"  # discharge to the grid (selling first)


@dataclass(frozen=True, slots=True)
class Battery:
    """Battery model."""

    capacity_kwh: float
    floor_kwh: float  # reserve (never discharged below)
    eff_charge: float = EFF_CHARGE
    eff_discharge: float = EFF_DISCHARGE
    wear_pln_kwh: float = 0.0  # per kWh discharged
    # Least profit per kWh sold from the battery (D-130): a planning penalty, not money.
    sell_margin_pln_kwh: float = 0.0

    @property
    def max_kwh(self) -> float:
        """Usable maximum."""
        return self.capacity_kwh


@dataclass(frozen=True, slots=True)
class HourInputs:
    """Everything one hour needs; ``sell`` already respects the export price threshold."""

    pv_kwh: float
    load_kwh: float
    buy: float
    sell: float
    export_allowed: bool  # SELL known and above the PV export threshold
    max_charge_kwh: float  # battery charge limit (current x voltage)
    max_discharge_kwh: float
    max_grid_charge_kwh: float
    max_export_kwh: float
    # Deposit (D-131): BUY's distribution part is cash, the rest and SELL count at ``deposit``.
    buy_distribution: float = 0.0
    deposit: float = 1.0

    @property
    def buy_eff(self) -> float:
        """What a kWh bought costs, the deposit weighed (D-131)."""
        return effective_buy(self.buy, self.buy_distribution, self.deposit)

    @property
    def sell_eff(self) -> float:
        """What a kWh sold is worth, the deposit weighed (D-131)."""
        return effective_sell(self.sell, self.deposit)


@dataclass(frozen=True, slots=True)
class HourResult:
    """Outcome of one simulated hour."""

    e_end: float
    grid_import: float  # gross, before netting
    grid_export: float
    discharge: float  # energy taken out of the battery (for wear)
    cost: float  # PLN, negative = revenue
    to_load: float = 0.0  # battery energy delivered to the house (after losses)
    grid_charge: float = 0.0  # drawn from the grid to charge the battery (before losses)
    # Planning penalty, not money: the required sale margin on battery energy sold (D-130).
    penalty: float = 0.0

    @property
    def objective(self) -> float:
        """What the planner minimises: money plus the penalty."""
        return self.cost + self.penalty


def _price(net_import: float, inputs: HourInputs) -> float:
    if net_import >= 0:
        return net_import * inputs.buy_eff
    return net_import * inputs.sell_eff  # negative: revenue


def simulate_hour(  # noqa: PLR0913 - one pure function with every knob explicit
    e: float,
    action: Action,
    level: float,
    inputs: HourInputs,
    battery: Battery,
    *,
    floor_kwh: float | None = None,
    target_kwh: float | None = None,
) -> HourResult:
    """Simulate one hour.

    ``level`` (0..1) scales the grid charge or battery sell power. ``floor_kwh`` overrides the
    battery floor for this hour (e.g. a slot SOC above the reserve); ``target_kwh`` stops grid
    charging there (the slot SOC of a charging slot).
    """
    floor = max(battery.floor_kwh, floor_kwh if floor_kwh is not None else 0.0)
    room = max(0.0, battery.max_kwh - e)
    net = inputs.pv_kwh - inputs.load_kwh
    surplus, deficit = max(net, 0.0), max(-net, 0.0)

    # PV surplus charges the battery first (all actions except selling, where it is exported).
    pv_charge = 0.0
    if action is not Action.BATTERY_SELL:
        pv_charge = min(surplus, inputs.max_charge_kwh, room / battery.eff_charge)
    stored = pv_charge * battery.eff_charge
    surplus -= pv_charge

    grid_charge = 0.0
    if action is Action.GRID_CHARGE:
        cap = battery.max_kwh if target_kwh is None else min(target_kwh, battery.max_kwh)
        headroom = min(
            inputs.max_charge_kwh - pv_charge, max(0.0, cap - e - stored) / battery.eff_charge
        )
        grid_charge = max(0.0, min(level * inputs.max_grid_charge_kwh, headroom))
        stored += grid_charge * battery.eff_charge

    available = max(0.0, e - floor) * battery.eff_discharge
    discharge_out = 0.0  # delivered (after losses)
    to_load = 0.0
    battery_export = 0.0
    if action is Action.SELF_USE:
        discharge_out = to_load = min(deficit, available, inputs.max_discharge_kwh)
    elif action is Action.BATTERY_SELL:
        to_load = min(deficit, available, inputs.max_discharge_kwh)
        left = min(available - to_load, inputs.max_discharge_kwh - to_load)
        export_room = max(0.0, inputs.max_export_kwh - surplus)
        battery_export = max(0.0, min(level * inputs.max_export_kwh, left, export_room))
        discharge_out = to_load + battery_export

    taken = discharge_out / battery.eff_discharge
    e_end = min(battery.max_kwh, max(0.0, e + stored - taken))

    grid_import = deficit - (discharge_out - battery_export) + grid_charge
    pv_export = min(surplus, max(0.0, inputs.max_export_kwh - battery_export))
    if not inputs.export_allowed and action is not Action.BATTERY_SELL:
        pv_export = 0.0  # curtailed: exporting below the threshold is not wanted
    grid_export = pv_export + battery_export
    cost = _price(grid_import - grid_export, inputs) + battery.wear_pln_kwh * taken
    penalty = battery.sell_margin_pln_kwh * battery_export
    return HourResult(
        e_end, max(grid_import, 0.0), grid_export, taken, cost, to_load, grid_charge, penalty
    )


def origin_after(
    e: float, g: float, result: HourResult, battery: Battery, floor_kwh: float | None = None
) -> tuple[float, float]:
    """Grid-origin energy after a simulated hour, and how much of it a sale took (kWh stored).

    The planner's bookkeeping (D-085): the house draws grid energy from the battery first, a sale
    takes the battery's own (PV) energy above the floor and only beyond that grid energy. The
    inverter does not know the origin, so a schedule replayed on other data may sell grid
    energy; plans without arbitrage must not (D-087).
    """
    floor = max(battery.floor_kwh, floor_kwh if floor_kwh is not None else 0.0)
    from_load = result.to_load / battery.eff_discharge
    g_left = max(0.0, min(g, e) - from_load)
    sold = max(0.0, result.discharge - from_load)
    own = max(0.0, e - from_load - max(g_left, floor))
    grid_sold = max(0.0, sold - own)
    g_end = max(0.0, g_left - grid_sold) + result.grid_charge * battery.eff_charge
    return min(g_end, result.e_end), grid_sold
