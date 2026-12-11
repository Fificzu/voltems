"""Shared base for VoltEMS entities: one service device, stable English entity ids."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, PANEL_TITLE
from .coordinator import VoltemsCoordinator


class VoltemsEntity(Entity):
    """Common identity of all VoltEMS entities."""

    _attr_has_entity_name = True

    def _init_voltems(self, platform: str, key: str, entry_id: str, version: str | None) -> None:
        # Fixed id as documented (<platform>.voltems_<key>) instead of one derived from the
        # name: HA derives ids from English translations, and ours are Polish copies (D-031).
        self.entity_id = f"{platform}.{DOMAIN}_{key}"
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry_id)},
            name=PANEL_TITLE,
            manufacturer=PANEL_TITLE,
            entry_type=DeviceEntryType.SERVICE,
            sw_version=version,
            configuration_url=f"homeassistant://{DOMAIN}",  # opens the panel
        )


class VoltemsCoordinatorEntity(VoltemsEntity, CoordinatorEntity[VoltemsCoordinator]):
    """Entity driven by the coordinator snapshot."""

    def __init__(
        self, coordinator: VoltemsCoordinator, platform: str, key: str, version: str | None
    ) -> None:
        super().__init__(coordinator)
        self._init_voltems(platform, key, coordinator.config_entry.entry_id, version)
