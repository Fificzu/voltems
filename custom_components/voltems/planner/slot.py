"""How the inverter runs one hour of a daily schedule (D-154).

One rule for every simulation of a schedule: the Manual estimate (``estimate.py``) and AUTO's
replay (``auto.schedule_cost``) follow the slot the way the runtime (``compile_runtime``) and
the inverter do. Two copies of this logic drifted apart: AUTO's replay sold below the hour's
threshold and left the battery idle in a charging slot already above its target.

- Charge from the grid: up to the slot SOC; above it the slot SOC is a floor and the battery
  covers the house down to it.
- Sell: only at a known price above zero that reaches the hour's threshold (and, in Manual,
  the sale floor, D-130); the sale runs down to the stop SOC (at least the slot SOC). Below the
  threshold, or at an unknown price, the runtime keeps normal work without PV export (fail
  closed). An hour that starts at or below its stop SOC is normal work with PV export, like the
  runtime's ``effective_state`` (D-156); reaching the stop within the hour is not split off.
- Anything else: normal work with the slot SOC as the floor; PV export by price, always or
  never.

Pure functions: no HA, no I/O.
"""

from __future__ import annotations

from dataclasses import dataclass

from .model import HourSetting, Mode, PvExport
from .power import charge_kw, discharge_kw
from .simulate import Action, HourInputs


@dataclass(frozen=True, slots=True)
class SlotRun:
    """What the inverter does in an hour: the action and its bounds (kWh)."""

    action: Action
    floor_kwh: float | None  # None = the battery's own floor
    target_kwh: float | None  # grid charging stops here
    selling: bool
    export_allowed: bool  # PV surplus may go to the grid (normal work and charging)


def pv_export_allowed(setting: HourSetting, sell: float | None) -> bool:
    """PV export rule of a Normal or Charge hour (unknown price: no export)."""
    if setting.pv_export is PvExport.ALWAYS:
        return True
    if setting.pv_export is PvExport.NEVER:
        return False
    return sell is not None and sell > 0 and sell >= (setting.min_sell_price or 0.0)


def slot_run(
    e_kwh: float,
    setting: HourSetting,
    sell: float | None,
    *,
    capacity_kwh: float,
    sell_floor_ok: bool = True,
) -> SlotRun:
    """Run ``setting`` from ``e_kwh`` stored at the SELL price ``sell`` (None = unknown).

    ``sell_floor_ok`` is the Manual sale floor (D-130); AUTO weighed it in the plan, and its
    runtime does not apply it.
    """
    slot = capacity_kwh * setting.tou_soc / 100
    if setting.mode is Mode.CHARGE and setting.grid_charge:
        export = pv_export_allowed(setting, sell)
        if e_kwh >= slot:
            return SlotRun(Action.SELF_USE, slot, None, selling=False, export_allowed=export)
        return SlotRun(Action.GRID_CHARGE, None, slot, selling=False, export_allowed=export)
    if setting.mode is Mode.SELL:
        threshold = setting.min_sell_price or 0.0
        if sell is not None and sell > 0 and sell >= threshold and sell_floor_ok:
            stop_pct = setting.sell_stop_soc
            if stop_pct is not None and e_kwh * 100 <= stop_pct * capacity_kwh:
                # At the stop the runtime works normally, the sale's PV export kept (D-156).
                return SlotRun(Action.SELF_USE, slot, None, selling=False, export_allowed=True)
            stop = capacity_kwh * max(setting.tou_soc, setting.sell_stop_soc or 0) / 100
            return SlotRun(Action.BATTERY_SELL, stop, None, selling=True, export_allowed=True)
        return SlotRun(Action.SELF_USE, slot, None, selling=False, export_allowed=False)
    return SlotRun(
        Action.SELF_USE, slot, None, selling=False, export_allowed=pv_export_allowed(setting, sell)
    )


@dataclass(frozen=True, slots=True)
class HourFlows:
    """Energy and prices of an hour (kWh for the part of the hour simulated)."""

    pv_kwh: float
    load_kwh: float
    buy: float
    sell: float | None
    buy_distribution: float = 0.0
    deposit: float = 1.0


def slot_inputs(  # noqa: PLR0913 - explicit inputs of a pure function
    setting: HourSetting,
    run: SlotRun,
    flows: HourFlows,
    *,
    fraction: float,
    voltage_v: float,
    slot_power_w: int | None,
) -> HourInputs:
    """Hour inputs with the limits the inverter gets for this hour (``fraction`` of it ahead)."""
    return HourInputs(
        pv_kwh=flows.pv_kwh,
        load_kwh=flows.load_kwh,
        buy=flows.buy,
        sell=flows.sell or 0.0,
        export_allowed=run.export_allowed,
        max_charge_kwh=charge_kw(setting.charge_current_a, voltage_v) * fraction,
        max_discharge_kwh=discharge_kw(setting.discharge_current_a, voltage_v, slot_power_w)
        * fraction,
        max_grid_charge_kwh=charge_kw(setting.grid_charge_current_a, voltage_v) * fraction,
        max_export_kwh=setting.export_limit_w / 1000 * fraction,
        buy_distribution=flows.buy_distribution,
        deposit=flows.deposit,
    )
