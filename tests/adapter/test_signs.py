"""Sign check: PV + grid + battery must add up to the house (D-158)."""

from __future__ import annotations

import pytest

from custom_components.voltems.adapter.signs import (
    CONFIRM_AFTER,
    SignVerdict,
    SignWatch,
    check_signs,
)

OK, UNKNOWN = SignVerdict.OK, SignVerdict.UNKNOWN
GRID, BATTERY = SignVerdict.GRID_REVERSED, SignVerdict.BATTERY_REVERSED


@pytest.mark.parametrize(
    ("pv", "grid", "battery", "load", "verdict"),
    [
        # Filip's reference night (D-026): grid charging, 200 W losses.
        (0, 8745, -5270, 3272, OK),
        (0, -8745, -5270, 3272, GRID),  # import mapped as negative
        (0, 8745, 5270, 3272, BATTERY),  # charging mapped as positive
        (6000, -2500, -2000, 1400, OK),  # sunny noon: export and charging
        (6000, 2500, -2000, 1400, GRID),
        (0, 30, 15, 60, OK),  # idle: nothing to judge, but it adds up
        (0, -150, 60, 200, UNKNOWN),  # too small to tell a flip from noise
        (0, 4000, -3000, 4500, UNKNOWN),  # does not add up either way: no guess
        (0, 2000, 2000, 0, UNKNOWN),  # either flip fits: ambiguous
    ],
)
def test_check_signs(
    pv: float, grid: float, battery: float, load: float, verdict: SignVerdict
) -> None:
    assert check_signs(pv, grid, battery, load) is verdict


def test_watch_needs_a_run_of_the_same_verdict_and_ignores_unknown() -> None:
    watch = SignWatch()
    for _ in range(CONFIRM_AFTER - 1):
        assert watch.observe(GRID) is False
        assert watch.observe(UNKNOWN) is False  # night gaps neither confirm nor reset
    assert watch.observe(GRID) is True
    assert watch.suspected is GRID
    assert watch.observe(GRID) is False  # raised once

    watch.observe(OK)
    assert watch.suspected is GRID  # one good reading does not clear it
    changed = [watch.observe(OK) for _ in range(CONFIRM_AFTER - 1)]
    assert changed[-1] is True
    assert watch.suspected is None


def test_alternating_readings_never_confirm() -> None:
    watch = SignWatch()
    for _ in range(5 * CONFIRM_AFTER):
        assert watch.observe(GRID) is False
        assert watch.observe(OK) is False
    assert watch.suspected is None
