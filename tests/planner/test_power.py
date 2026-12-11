"""Battery power limits of the hour model (D-123)."""

from __future__ import annotations

import pytest

from custom_components.voltems.planner.power import NOMINAL_VOLTAGE, charge_kw, discharge_kw


def test_charge_uses_the_measured_voltage() -> None:
    assert charge_kw(100, 54.0) == pytest.approx(5.4)
    assert charge_kw(None, 54.0) == 0.0


def test_discharge_voltage_is_capped_at_nominal() -> None:
    # A reading taken while charging (54 V) must not overstate the discharge.
    assert discharge_kw(100, 54.0, None) == pytest.approx(100 * NOMINAL_VOLTAGE / 1000)
    assert discharge_kw(100, 50.0, None) == pytest.approx(5.0)


def test_slot_power_caps_the_discharge() -> None:
    """17.11 (D-121): 180 A allowed, slot power 8000 W, the sale ran at 8.0 kW AC."""
    assert discharge_kw(180, 54.0, 8000) == pytest.approx(8.0)
    assert discharge_kw(180, 54.0, None) == pytest.approx(180 * NOMINAL_VOLTAGE / 1000)
    assert discharge_kw(50, 54.0, 8000) == pytest.approx(50 * NOMINAL_VOLTAGE / 1000)
    assert discharge_kw(180, 54.0, 0) == pytest.approx(180 * NOMINAL_VOLTAGE / 1000)
