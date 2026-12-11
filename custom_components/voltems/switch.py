"""Master switch for inverter control (``switch.voltems_control``).

Turning it on goes through ``ControlService.async_enable``: refused with the reasons (writes
locked until E4b, data not OK, external changes in the last 15 min, D-094). Turning it off from
HA loads the safe profile first (the panel offers the choice, D-098).
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN, SIGNAL_UPDATE
from .coordinator import ControlState, VoltemsConfigEntry, VoltemsRuntimeData
from .entity import VoltemsEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VoltemsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the control switch."""
    runtime = entry.runtime_data
    async_add_entities([VoltemsControlSwitch(entry.entry_id, runtime.version, runtime)])


class VoltemsControlSwitch(VoltemsEntity, SwitchEntity):
    """Inverter control master switch."""

    def __init__(self, entry_id: str, version: str | None, runtime: VoltemsRuntimeData) -> None:
        self._init_voltems("switch", "control", entry_id, version)
        self._runtime = runtime
        self._controls: ControlState = runtime.controls

    async def async_added_to_hass(self) -> None:
        """Follow control changes made elsewhere (panel, restore after a reload) at once."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(self.hass, SIGNAL_UPDATE, self.async_write_ha_state)
        )

    @property
    def is_on(self) -> bool:
        """Whether VoltEMS may write to the inverter."""
        return self._controls.control_enabled

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn control on, or refuse with the reasons (writes stay locked until E4b)."""
        blocked = await self._runtime.control.async_enable()
        if blocked:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="control_blocked",
                translation_placeholders={"reasons": ", ".join(b.value for b in blocked)},
            )
        self.async_write_ha_state()
        async_dispatcher_send(self.hass, SIGNAL_UPDATE)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn control off, loading the safe profile first (when control was on)."""
        await self._runtime.control.async_disable(safe_profile=True)
        self.async_write_ha_state()
        async_dispatcher_send(self.hass, SIGNAL_UPDATE)
