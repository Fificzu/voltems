"""A reversed power sign is raised in Repairs once confirmed (D-158)."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant.common import MockConfigEntry

from custom_components.voltems.adapter.fields import Polarity
from custom_components.voltems.adapter.mapping import FieldMapping
from custom_components.voltems.adapter.signs import CONFIRM_AFTER
from custom_components.voltems.const import DOMAIN

from .conftest import async_setup_voltems

GRID = "sensor.deye_grid_ct_power"
ISSUE = "sign_grid_reversed"


async def _refresh(hass: HomeAssistant, entry: MockConfigEntry, times: int) -> None:
    coordinator = entry.runtime_data.coordinator
    for _ in range(times):
        await coordinator.async_refresh()
    await hass.async_block_till_done()


async def test_reversed_grid_sign_is_raised_and_cleared(
    hass: HomeAssistant, sunsynk_device: str
) -> None:
    # The reference reading is a night grid charge; mapped as "positive is export" it no
    # longer adds up, and flipping the grid makes it fit again.
    wrong = FieldMapping(GRID, Polarity.POSITIVE_IS_EXPORT)
    entry = await async_setup_voltems(hass, sunsynk_device, overrides={"grid_power": wrong})
    issues = ir.async_get(hass)

    await _refresh(hass, entry, CONFIRM_AFTER - 2)
    assert issues.async_get_issue(DOMAIN, ISSUE) is None  # not on a few readings
    await _refresh(hass, entry, 2)
    assert issues.async_get_issue(DOMAIN, ISSUE) is not None

    # The source changes its sign convention: the balance fits again, the issue goes away.
    state = hass.states.get(GRID)
    assert state is not None
    hass.states.async_set(GRID, "-8744.75", state.attributes)
    await _refresh(hass, entry, CONFIRM_AFTER)
    assert issues.async_get_issue(DOMAIN, ISSUE) is None


async def test_correct_signs_raise_nothing(hass: HomeAssistant, sunsynk_device: str) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)
    await _refresh(hass, entry, 2 * CONFIRM_AFTER)
    issues = ir.async_get(hass)
    assert issues.async_get_issue(DOMAIN, ISSUE) is None
    assert issues.async_get_issue(DOMAIN, "sign_battery_reversed") is None
