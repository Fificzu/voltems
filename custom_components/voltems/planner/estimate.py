"""Estimate of a Manual draft over the next 24 h (D-117): what the settings would earn.

The draft is a daily cycle, so the 24 hours from now each take the setting of their local hour
(an hour already gone today runs tomorrow). Every hour is simulated with the planner's own
hour model (``simulate_hour``) from the forecasts (PV p50, consumption) and the final prices,
the way the inverter would follow the slot: the slot SOC is the floor (charge target when
charging from the grid), selling only above the hour's price threshold (like the runtime
rule), PV export by price, always or never.

The same horizon simulated with Normal operation all day is the baseline. The difference,
with the battery energy left at the end valued at the cheapest refill price, is the gain of
the draft. Wear cost is not counted: this is money exchanged with the grid.

A pure function: no HA, no I/O.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import Any, Final

from .deposit import effective_buy
from .model import DaySchedule, HourSetting, Mode, PvExport
from .power import charge_kw, discharge_kw
from .simulate import EFF_CHARGE, EFF_DISCHARGE, Action, Battery, HourInputs, simulate_hour

HOURS: Final = 24


@dataclass(frozen=True, slots=True)
class EstimateHour:
    """Inputs of one hour (UTC start); ``fraction`` < 1 for the hour already under way."""

    start: datetime
    buy: float | None
    sell: float | None
    sell_estimated: bool
    pv: float | None
    load: float | None
    fraction: float = 1.0
    # Least price a Sell hour must also reach, like the runtime (D-130); None = never sells.
    sell_floor: float | None = 0.0
    buy_distribution: float | None = None  # cash part of BUY (D-131)
    deposit_value: float = 1.0  # what a zloty of deposit is worth (D-131)


@dataclass(frozen=True, slots=True)
class EstimatedHour:
    """What the draft does in one hour."""

    start: datetime
    mode: str
    soc_start: float
    soc_end: float
    grid_import: float
    grid_export: float
    cost: float
    selling: bool

    def to_dict(self) -> dict[str, Any]:
        """Serialise for the panel."""
        return {
            "start": self.start.isoformat(),
            "mode": self.mode,
            "soc_start": round(self.soc_start, 1),
            "soc_end": round(self.soc_end, 1),
            "grid_import": round(self.grid_import, 3),
            "grid_export": round(self.grid_export, 3),
            "cost": round(self.cost, 4),
            "selling": self.selling,
        }


@dataclass(frozen=True, slots=True)
class ScheduleEstimate:
    """The draft against Normal operation over the same hours."""

    hours: tuple[EstimatedHour, ...]
    cost: float  # PLN paid to the grid (negative = earned) = purchase - revenue
    purchase: float  # PLN, hours with a net import
    revenue: float  # PLN, hours with a net export
    baseline_cost: float
    end_value: float  # PLN, battery energy left at the end, at the refill price
    baseline_end_value: float
    imported: float
    exported: float
    sold_from_battery: float
    estimated_prices: bool  # some sell prices are estimates (not published yet)
    # Sales and the energy part of purchases count at the deposit's value (D-131).
    deposit_value: float = 1.0

    @property
    def gain(self) -> float:
        """How much better than Normal operation, the energy left included."""
        return (self.baseline_cost - self.baseline_end_value) - (self.cost - self.end_value)

    def to_dict(self) -> dict[str, Any]:
        """Serialise for the panel."""
        return {
            "cost": round(self.cost, 2),
            "purchase": round(self.purchase, 2),
            "revenue": round(self.revenue, 2),
            "baseline_cost": round(self.baseline_cost, 2),
            "end_value": round(self.end_value, 2),
            "baseline_end_value": round(self.baseline_end_value, 2),
            "gain": round(self.gain, 2),
            "imported": round(self.imported, 2),
            "exported": round(self.exported, 2),
            "sold_from_battery": round(self.sold_from_battery, 2),
            "soc_end": round(self.hours[-1].soc_end, 1) if self.hours else None,
            "estimated_prices": self.estimated_prices,
            "deposit_value": self.deposit_value,
            "hours": [h.to_dict() for h in self.hours],
        }


@dataclass(frozen=True, slots=True)
class EstimateLimits:
    """Battery and conversion constants of the installation."""

    capacity_kwh: float
    soc_min: int  # the inverter's own floor
    voltage_v: float  # measured battery voltage (charge power; discharge caps it, D-123)
    eff_charge: float = EFF_CHARGE
    eff_discharge: float = EFF_DISCHARGE
    slot_power_w: int | None = None  # ToU slot power: caps the discharge (D-123)


def _pv_export(setting: HourSetting, sell: float | None) -> bool:
    if setting.pv_export is PvExport.ALWAYS:
        return True
    if setting.pv_export is PvExport.NEVER:
        return False
    return sell is not None and sell > 0 and sell >= (setting.min_sell_price or 0.0)


def _step(
    e: float, setting: HourSetting, hour: EstimateHour, limits: EstimateLimits
) -> tuple[Action, float | None, float | None, bool]:
    """Return the action, floor and target (kWh) of an hour, as the inverter follows the slot."""
    capacity = limits.capacity_kwh
    slot = capacity * setting.tou_soc / 100
    if setting.mode is Mode.CHARGE and setting.grid_charge:
        if e >= slot:
            return Action.SELF_USE, slot, None, False  # above the target: the slot is a floor
        return Action.GRID_CHARGE, None, slot, False
    if setting.mode is Mode.SELL:
        threshold = setting.min_sell_price or 0.0
        floor_ok = hour.sell_floor is not None and (hour.sell or 0.0) >= hour.sell_floor
        if hour.sell is not None and hour.sell > 0 and hour.sell >= threshold and floor_ok:
            stop = max(setting.tou_soc, setting.sell_stop_soc or 0)
            return Action.BATTERY_SELL, capacity * stop / 100, None, True
        # Below the threshold (or unknown): the runtime keeps normal work (fail-closed).
    return Action.SELF_USE, slot, None, False


def _simulate(
    schedule: DaySchedule,
    hours: Sequence[EstimateHour],
    soc_now: float,
    limits: EstimateLimits,
    tz: tzinfo,
) -> tuple[list[EstimatedHour], float]:
    battery = Battery(
        capacity_kwh=limits.capacity_kwh,
        floor_kwh=limits.capacity_kwh * limits.soc_min / 100,
        eff_charge=limits.eff_charge,
        eff_discharge=limits.eff_discharge,
    )
    e = limits.capacity_kwh * soc_now / 100
    out: list[EstimatedHour] = []
    total = 0.0
    for hour in hours:
        setting = schedule.hours[hour.start.astimezone(tz).hour]
        f = hour.fraction
        action, floor, target, selling = _step(e, setting, hour, limits)
        inputs = HourInputs(
            pv_kwh=(hour.pv or 0.0) * f,
            load_kwh=(hour.load or 0.0) * f,
            buy=hour.buy or 0.0,
            sell=hour.sell or 0.0,
            export_allowed=_pv_export(setting, hour.sell),
            max_charge_kwh=charge_kw(setting.charge_current_a, limits.voltage_v) * f,
            max_discharge_kwh=discharge_kw(
                setting.discharge_current_a, limits.voltage_v, limits.slot_power_w
            )
            * f,
            max_grid_charge_kwh=charge_kw(setting.grid_charge_current_a, limits.voltage_v) * f,
            max_export_kwh=setting.export_limit_w / 1000 * f,
            buy_distribution=hour.buy_distribution or 0.0,
            deposit=hour.deposit_value,
        )
        result = simulate_hour(e, action, 1.0, inputs, battery, floor_kwh=floor, target_kwh=target)
        out.append(
            EstimatedHour(
                hour.start,
                "sell" if selling else setting.mode.value,
                100 * e / limits.capacity_kwh,
                100 * result.e_end / limits.capacity_kwh,
                result.grid_import,
                result.grid_export,
                result.cost,
                selling,
            )
        )
        total += result.cost
        e = result.e_end
    return out, total


def refill_price(hours: Sequence[EstimateHour], eff_charge: float) -> float:
    """PLN per stored kWh: the cheapest buy price in the horizon, over the charge losses."""
    buys = [
        effective_buy(h.buy, h.buy_distribution, h.deposit_value)
        for h in hours
        if h.buy is not None
    ]
    return min(buys) / eff_charge if buys else 0.0


def estimate_schedule(  # noqa: PLR0913 - every input explicit
    schedule: DaySchedule,
    baseline: DaySchedule,
    hours: Sequence[EstimateHour],
    *,
    soc_now: float,
    limits: EstimateLimits,
    tz: tzinfo,
) -> ScheduleEstimate | None:
    """Simulate ``schedule`` and ``baseline`` over ``hours``; None without the needed data."""
    if not hours or any(h.buy is None or h.load is None for h in hours):
        return None  # fail-closed: no number rather than a made-up one
    draft, cost = _simulate(schedule, hours, soc_now, limits, tz)
    base, base_cost = _simulate(baseline, hours, soc_now, limits, tz)
    price = refill_price(hours, limits.eff_charge)

    def value(rows: Sequence[EstimatedHour]) -> float:
        return limits.capacity_kwh * rows[-1].soc_end / 100 * price if rows else 0.0

    sold = 0.0
    for row, hour in zip(draft, hours, strict=True):
        if row.selling:
            sold += max(0.0, row.grid_export - max(0.0, (hour.pv or 0.0) - (hour.load or 0.0)))
    return ScheduleEstimate(
        hours=tuple(draft),
        cost=cost,
        purchase=sum(max(0.0, r.cost) for r in draft),
        revenue=sum(max(0.0, -r.cost) for r in draft),
        baseline_cost=base_cost,
        end_value=value(draft),
        baseline_end_value=value(base),
        imported=sum(r.grid_import for r in draft),
        exported=sum(r.grid_export for r in draft),
        sold_from_battery=sold,
        estimated_prices=any(h.sell_estimated for h in hours),
        deposit_value=hours[0].deposit_value,
    )
