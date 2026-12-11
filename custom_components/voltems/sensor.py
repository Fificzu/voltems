"""Sensors: overall status, current BUY/SELL price and the PV forecast for today/tomorrow."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import UnitOfEnergy
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .coordinator import Status, VoltemsConfigEntry, VoltemsCoordinator, describe_issue
from .data.forecast_service import ForecastService
from .data.price_service import PriceService
from .entity import VoltemsCoordinatorEntity, VoltemsEntity

PRICE_UNIT = "PLN/kWh"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VoltemsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add VoltEMS sensors."""
    runtime = entry.runtime_data
    entry_id = entry.entry_id
    async_add_entities(
        [
            VoltemsStatusSensor(runtime.coordinator, runtime.version),
            VoltemsBuyPriceSensor(runtime.prices, entry_id, runtime.version),
            VoltemsSellPriceSensor(runtime.prices, entry_id, runtime.version),
            VoltemsPvForecastSensor(runtime.forecast, 0, entry_id, runtime.version),
            VoltemsPvForecastSensor(runtime.forecast, 1, entry_id, runtime.version),
        ]
    )


class VoltemsStatusSensor(VoltemsCoordinatorEntity, SensorEntity):
    """Overall data status; attributes list the issues and available features."""

    _attr_device_class = SensorDeviceClass.ENUM

    def __init__(self, coordinator: VoltemsCoordinator, version: str | None) -> None:
        super().__init__(coordinator, "sensor", "status", version)
        self._attr_options = [status.value for status in Status]

    @property
    def native_value(self) -> str:
        """Current status."""
        return self.coordinator.data.status.value

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Issues and feature availability (language-neutral codes)."""
        data = self.coordinator.data
        state = data.read.state
        return {
            "issues": [describe_issue(issue) for issue in data.read.issues],
            "feature_read": data.features.read,
            "feature_tou": data.features.tou,
            "feature_control": data.features.control,
            "heartbeat": state.heartbeat_at.isoformat() if state else None,
        }


class _PriceSensor(VoltemsEntity, SensorEntity):
    """Current-hour price; updates on new prices and at every full hour."""

    _attr_native_unit_of_measurement = PRICE_UNIT
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 2
    _attr_should_poll = False

    def __init__(self, prices: PriceService, key: str, entry_id: str, version: str | None) -> None:
        self._prices = prices
        self._init_voltems("sensor", key, entry_id, version)

    async def async_added_to_hass(self) -> None:
        """Follow the price service."""
        self.async_on_remove(self._prices.async_add_listener(self._updated))

    @callback
    def async_entity_id_changed(self, old_entity_id: str) -> None:
        """Nothing is keyed on the entity_id: change it in place (HA 2026.11, D-129)."""

    @callback
    def _updated(self) -> None:
        self.async_write_ha_state()


class VoltemsBuyPriceSensor(_PriceSensor):
    """Final BUY price (gross) of the current hour; unknown without a tariff."""

    def __init__(self, prices: PriceService, entry_id: str, version: str | None) -> None:
        super().__init__(prices, "buy_price", entry_id, version)

    @property
    def native_value(self) -> float | None:
        """Gross PLN/kWh."""
        row = self._prices.now()
        return row.buy_final_pln_kwh if row is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Tariff zone of the current hour."""
        row = self._prices.now()
        return {"zone": row.zone if row is not None else None}


class VoltemsSellPriceSensor(_PriceSensor):
    """Prosumer SELL value of the current hour (hourly RCE x coefficient)."""

    def __init__(self, prices: PriceService, entry_id: str, version: str | None) -> None:
        super().__init__(prices, "sell_price", entry_id, version)

    @property
    def native_value(self) -> float | None:
        """PLN/kWh."""
        row = self._prices.now()
        return row.sell_final_pln_kwh if row is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Hourly RCE (net PLN/kWh) behind the value."""
        row = self._prices.now()
        return {"rce": row.rce_pln_kwh if row is not None else None}


class VoltemsPvForecastSensor(VoltemsEntity, SensorEntity):
    """PV forecast (p50) for today or tomorrow in kWh; p10/p90 as attributes."""

    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_suggested_display_precision = 1
    _attr_should_poll = False

    def __init__(
        self, forecast: ForecastService, offset: int, entry_id: str, version: str | None
    ) -> None:
        self._forecast = forecast
        self._offset = offset
        key = "pv_forecast_today" if offset == 0 else "pv_forecast_tomorrow"
        self._init_voltems("sensor", key, entry_id, version)

    async def async_added_to_hass(self) -> None:
        """Follow the forecast service."""
        self.async_on_remove(self._forecast.async_add_listener(self._updated))

    @callback
    def async_entity_id_changed(self, old_entity_id: str) -> None:
        """Nothing is keyed on the entity_id: change it in place (HA 2026.11, D-129)."""

    @callback
    def _updated(self) -> None:
        self.async_write_ha_state()

    def _summary(self) -> Any:
        day = dt_util.now().date() + timedelta(days=self._offset)
        return self._forecast.day(day)[1]

    @property
    def available(self) -> bool:
        """Only with Solcast configured."""
        return self._forecast.configured

    @property
    def native_value(self) -> float | None:
        """Day total, p50; an incomplete day (``complete: false``) sums the known hours only."""
        summary = self._summary()
        return round(summary.pv_p50, 2) if summary.pv_p50 is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Pessimistic (p10) and optimistic (p90) totals; ``complete`` false = partial day."""
        summary = self._summary()
        return {
            "p10": round(summary.pv_p10, 2) if summary.pv_p10 is not None else None,
            "p90": round(summary.pv_p90, 2) if summary.pv_p90 is not None else None,
            "complete": summary.pv_complete,
        }
