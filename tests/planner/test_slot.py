"""How the inverter runs one schedule hour (D-154), shared by the Manual estimate and AUTO."""

from __future__ import annotations

from dataclasses import replace

import pytest

from custom_components.voltems.planner.model import HourSetting, Mode, PvExport
from custom_components.voltems.planner.simulate import Action
from custom_components.voltems.planner.slot import HourFlows, SlotRun, slot_inputs, slot_run

CAP = 10.0
NORMAL = HourSetting(
    mode=Mode.NORMAL,
    tou_soc=20,
    charge_current_a=100,
    discharge_current_a=100,
    export_limit_w=5000,
    min_sell_price=0.2,
    pv_export=PvExport.BY_PRICE,
)
CHARGE = replace(NORMAL, mode=Mode.CHARGE, tou_soc=80, grid_charge=True, grid_charge_current_a=40)
SELL = replace(NORMAL, mode=Mode.SELL, tou_soc=20, sell_stop_soc=50, min_sell_price=1.0)


def test_charging_slot_charges_up_to_its_target_then_is_a_floor() -> None:
    assert slot_run(5.0, CHARGE, 0.5, capacity_kwh=CAP) == SlotRun(
        Action.GRID_CHARGE, None, 8.0, selling=False, export_allowed=True
    )
    # Above the target the inverter covers the house from the battery down to it.
    assert slot_run(9.0, CHARGE, 0.5, capacity_kwh=CAP) == SlotRun(
        Action.SELF_USE, 8.0, None, selling=False, export_allowed=True
    )


def test_sale_runs_to_the_stop_soc_only_at_a_price_the_runtime_accepts() -> None:
    assert slot_run(9.0, SELL, 1.5, capacity_kwh=CAP) == SlotRun(
        Action.BATTERY_SELL, 5.0, None, selling=True, export_allowed=True
    )
    blocked = SlotRun(Action.SELF_USE, 2.0, None, selling=False, export_allowed=False)
    # Below the threshold, unknown, not above zero, or below the Manual sale floor (D-130):
    # normal work without PV export (compile_runtime's sell_blocked).
    for price in (0.9, None, 0.0):
        assert slot_run(9.0, SELL, price, capacity_kwh=CAP) == blocked
    assert slot_run(9.0, SELL, 1.5, capacity_kwh=CAP, sell_floor_ok=False) == blocked


def test_sale_without_a_stop_runs_to_the_slot_soc() -> None:
    run = slot_run(9.0, replace(SELL, sell_stop_soc=None), 1.5, capacity_kwh=CAP)
    assert run.floor_kwh == pytest.approx(2.0)


@pytest.mark.parametrize(
    ("pv_export", "sell", "allowed"),
    [
        (PvExport.BY_PRICE, 0.3, True),
        (PvExport.BY_PRICE, 0.1, False),  # below the hour's 0.2
        (PvExport.BY_PRICE, None, False),  # unknown: fail closed
        (PvExport.ALWAYS, None, True),
        (PvExport.NEVER, 2.0, False),
    ],
)
def test_normal_work_exports_pv_by_the_hour_rule(
    pv_export: PvExport, sell: float | None, allowed: bool
) -> None:
    run = slot_run(5.0, replace(NORMAL, pv_export=pv_export), sell, capacity_kwh=CAP)
    assert run == SlotRun(Action.SELF_USE, 2.0, None, selling=False, export_allowed=allowed)


def test_limits_are_the_hours_own() -> None:
    setting = replace(CHARGE, charge_current_a=60, discharge_current_a=200, export_limit_w=3000)
    run = slot_run(5.0, setting, 0.5, capacity_kwh=CAP)
    flows = HourFlows(pv_kwh=1.0, load_kwh=0.5, buy=0.6, sell=None)
    inputs = slot_inputs(setting, run, flows, fraction=0.5, voltage_v=50.0, slot_power_w=8000)
    assert inputs.max_charge_kwh == pytest.approx(3.0 * 0.5)
    assert inputs.max_discharge_kwh == pytest.approx(8.0 * 0.5)  # 10 kW capped by the slot
    assert inputs.max_grid_charge_kwh == pytest.approx(2.0 * 0.5)
    assert inputs.max_export_kwh == pytest.approx(3.0 * 0.5)
    assert inputs.sell == 0.0
    assert inputs.export_allowed is run.export_allowed


def test_hour_starting_at_its_stop_works_normally_like_the_runtime() -> None:
    # D-156: effective_state switches a sale at or below its stop to normal work (PV export of
    # the sale kept); the slot SOC is the floor again, so the battery covers the house.
    normal = SlotRun(Action.SELF_USE, 2.0, None, selling=False, export_allowed=True)
    assert slot_run(5.0, SELL, 1.5, capacity_kwh=CAP) == normal  # at the 50 % stop
    assert slot_run(4.0, SELL, 1.5, capacity_kwh=CAP) == normal
    assert slot_run(5.1, SELL, 1.5, capacity_kwh=CAP).action is Action.BATTERY_SELL
