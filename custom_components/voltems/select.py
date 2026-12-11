"""Operating mode (``select.voltems_mode``): Manual / AUTO.

AUTO plans continuously; with the control switch off it is the shadow mode (D-071). Selecting a
mode never touches the inverter.
"""

from __future__ import annotations

from enum import StrEnum

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN, SIGNAL_UPDATE
from .coordinator import VoltemsConfigEntry, VoltemsRuntimeData
from .entity import VoltemsEntity


class Mode(StrEnum):
    """Operating modes."""

    MANUAL = "manual"
    AUTO = "auto"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VoltemsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the mode select."""
    runtime = entry.runtime_data
    async_add_entities([VoltemsModeSelect(entry.entry_id, runtime.version, runtime)])


class VoltemsModeSelect(VoltemsEntity, SelectEntity):
    """Mode select (persisted in the options)."""

    _attr_should_poll = False

    def __init__(self, entry_id: str, version: str | None, runtime: VoltemsRuntimeData) -> None:
        self._init_voltems("select", "mode", entry_id, version)
        self._attr_options = [mode.value for mode in Mode]
        self._runtime = runtime
        self._controls = runtime.controls

    async def async_added_to_hass(self) -> None:
        """Follow mode changes made from the panel."""
        self.async_on_remove(
            async_dispatcher_connect(self.hass, SIGNAL_UPDATE, self.async_write_ha_state)
        )

    @callback
    def async_entity_id_changed(self, old_entity_id: str) -> None:
        """Nothing is keyed on the entity_id: change it in place (HA 2026.11, D-129)."""

    @property
    def current_option(self) -> str:
        """Active mode."""
        return self._controls.mode

    async def async_select_option(self, option: str) -> None:
        """Switch the mode (AUTO is free until licensing, E8)."""
        if option not in self._attr_options:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="auto_unavailable")
        await self._runtime.auto.async_set_mode(option)
        self.async_write_ha_state()
