"""Binary sensors: data health, ToU in sync, and two signals for automations (D-145)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import SIGNAL_UPDATE
from .coordinator import VoltemsConfigEntry, VoltemsCoordinator
from .data.automation import CheapHour, PricedHour, cheap_hour, pv_surplus, pv_surplus_w
from .data.price_service import PriceService
from .entity import VoltemsCoordinatorEntity, VoltemsEntity
from .executor.monitor import ToUMonitor


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VoltemsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add VoltEMS binary sensors."""
    runtime = entry.runtime_data
    async_add_entities(
        [
            VoltemsDataOkSensor(runtime.coordinator, runtime.version),
            VoltemsTouInSyncSensor(entry.entry_id, runtime.version, runtime.tou),
            VoltemsCheapHourSensor(runtime.prices, entry.entry_id, runtime.version),
            VoltemsPvSurplusSensor(runtime.coordinator, runtime.version),
        ]
    )


class VoltemsDataOkSensor(VoltemsCoordinatorEntity, BinarySensorEntity):
    """On when every required field is readable and the data is fresh (D-029)."""

    def __init__(self, coordinator: VoltemsCoordinator, version: str | None) -> None:
        super().__init__(coordinator, "binary_sensor", "data_ok", version)

    @property
    def is_on(self) -> bool:
        """Data OK."""
        return self.coordinator.data.read.ok


class VoltemsTouInSyncSensor(VoltemsEntity, BinarySensorEntity):
    """On when the physical ToU equals the expected program; unknown when not comparable."""

    _attr_should_poll = False

    def __init__(self, entry_id: str, version: str | None, monitor: ToUMonitor) -> None:
        self._init_voltems("binary_sensor", "tou_in_sync", entry_id, version)
        self._monitor = monitor

    async def async_added_to_hass(self) -> None:
        """Follow the monitor (it fires the hass-wide update signal)."""
        self.async_on_remove(
            async_dispatcher_connect(self.hass, SIGNAL_UPDATE, self.async_write_ha_state)
        )

    @callback
    def async_entity_id_changed(self, old_entity_id: str) -> None:
        """Nothing is keyed on the entity_id: change it in place (HA 2026.11, D-129)."""

    @property
    def is_on(self) -> bool | None:
        """In sync (``None`` = no expected program or partial readback)."""
        return self._monitor.report.in_sync

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Why: sync status and the differing slot fields."""
        report = self._monitor.report
        return {
            "status": report.status.value,
            "differences": [f"prog{slot}_{part}" for slot, part in report.differences],
        }


class VoltemsCheapHourSensor(VoltemsEntity, BinarySensorEntity):
    """On in the cheapest hours ahead (BUY within 0.05 zl of the cheapest in 24 h, D-145)."""

    _attr_should_poll = False

    def __init__(self, prices: PriceService, entry_id: str, version: str | None) -> None:
        self._init_voltems("binary_sensor", "cheap_hour", entry_id, version)
        self._prices = prices

    async def async_added_to_hass(self) -> None:
        """Follow the price service (new prices and every full hour)."""
        self.async_on_remove(self._prices.async_add_listener(self.async_write_ha_state))

    @callback
    def async_entity_id_changed(self, old_entity_id: str) -> None:
        """Nothing is keyed on the entity_id: change it in place (HA 2026.11, D-129)."""

    def _signal(self) -> CheapHour | None:
        today = dt_util.now().date()
        rows = [*self._prices.day(today), *self._prices.day(today + timedelta(days=1))]
        hours = [PricedHour(r.start, r.buy_final_pln_kwh) for r in rows]
        return cheap_hour(hours, dt_util.utcnow())

    @property
    def is_on(self) -> bool | None:
        """Cheap now (``None`` = the BUY price now is unknown)."""
        signal = self._signal()
        return signal.on if signal is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Prices behind the signal and when it changes."""
        signal = self._signal()
        if signal is None:
            return {}
        return {
            "price": signal.price,
            "cheapest_24h": signal.cheapest,
            "threshold": signal.threshold,
            "until": signal.until.isoformat() if signal.until else None,
            "next_start": signal.next_start.isoformat() if signal.next_start else None,
            "known_hours": signal.known_hours,
        }


class VoltemsPvSurplusSensor(VoltemsCoordinatorEntity, BinarySensorEntity):
    """On while PV is spare: house covered, battery full or charging less than PV (D-145)."""

    def __init__(self, coordinator: VoltemsCoordinator, version: str | None) -> None:
        super().__init__(coordinator, "binary_sensor", "pv_surplus", version)
        self._on = False

    @callback
    def _handle_coordinator_update(self) -> None:
        state = self.coordinator.data.read.state
        if state is not None:
            self._on = pv_surplus(
                pv_w=state.pv_power_w,
                load_w=state.load_power_w,
                battery_w=state.battery_power_w,
                grid_w=state.grid_power_w,
                soc=state.battery_soc,
                was_on=self._on,
            )
        super()._handle_coordinator_update()

    @property
    def is_on(self) -> bool | None:
        """Spare PV now (``None`` = no valid inverter data)."""
        return self._on if self.coordinator.data.read.ok else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """PV power left after the house."""
        state = self.coordinator.data.read.state
        if state is None:
            return {}
        return {"surplus_w": round(pv_surplus_w(state.pv_power_w, state.load_power_w))}
