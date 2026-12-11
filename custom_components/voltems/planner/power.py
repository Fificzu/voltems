"""Battery power limits of the hour model (D-123): current x voltage, capped by the ToU slot.

Pure, no HA imports. Shared by the Manual estimate and the AUTO planner.
"""

from __future__ import annotations

from typing import Final

NOMINAL_VOLTAGE: Final = 51.2  # V, LiFePO4 16S


def charge_kw(current_a: float | None, voltage_v: float) -> float:
    """Charge power from the current at the measured voltage (charging runs at a high one)."""
    return max(0.0, (current_a or 0.0) * voltage_v / 1000)


def discharge_kw(current_a: float | None, voltage_v: float, slot_power_w: int | None) -> float:
    """Discharge power the inverter delivers (after battery losses, D-123).

    The voltage is capped at the nominal one: a reading taken while charging (53-54 V) would
    overstate the power by 5-10 %, while discharging the battery sits at 51-53 V. The ToU slot
    power caps what the inverter takes from the battery: on 17.11 the sale ran at 8.0 kW AC
    (8.4 kW DC) with 180 A allowed and a slot power of 8000 W (D-121).
    """
    kw = max(0.0, (current_a or 0.0) * min(voltage_v, NOMINAL_VOLTAGE) / 1000)
    if slot_power_w is not None and slot_power_w > 0:
        kw = min(kw, slot_power_w / 1000)
    return kw
