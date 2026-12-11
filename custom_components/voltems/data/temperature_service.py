"""Outdoor temperature for the consumption forecast (D-133): measured history and forecast.

Sources, as chosen in Settings > Heating and temperature:

- a temperature sensor: hourly means from its long-term statistics (months of history at once);
- a weather entity: its ``temperature`` attribute from the recorder (about 10 days), kept in
  VoltEMS's own store so the history grows beyond the recorder's;
- Open-Meteo (opt-in): one request gives the past 35 days and the next 3;
- forecast: a weather entity's hourly forecast (``weather.get_forecasts``, a read) or Open-Meteo.

Never raises: without temperature the forecast stays on v2.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta
import logging
import math
from typing import Any, Final

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store

from .heating import SENSOR_DOMAIN, WEATHER_DOMAIN, HeatingSettings
from .open_meteo import SOURCE as OPEN_METEO
from .open_meteo import async_fetch

_LOGGER = logging.getLogger(__name__)

HOUR: Final = timedelta(hours=1)
STORE_KEY: Final = "voltems.temperature"
STORE_VERSION: Final = 1
KEEP_DAYS: Final = 45
HISTORY_DAYS: Final = 35


def hour_start(t: datetime) -> datetime:
    """Start of the UTC hour containing ``t``."""
    return t.astimezone(UTC).replace(minute=0, second=0, microsecond=0)


def hourly_means(
    samples: Iterable[tuple[datetime, float]], start: datetime, end: datetime
) -> dict[datetime, float]:
    """Mean per UTC hour of state samples; an hour without a change keeps the last value."""
    ordered = sorted((t, v) for t, v in samples if math.isfinite(v))
    out: dict[datetime, float] = {}
    i, last = 0, None
    h = hour_start(start)
    while h < end:
        bucket: list[float] = []
        while i < len(ordered) and ordered[i][0] < h + HOUR:
            if ordered[i][0] >= h:
                bucket.append(ordered[i][1])
            last = ordered[i][1]
            i += 1
        if bucket:
            out[h] = sum(bucket) / len(bucket)
        elif last is not None:
            out[h] = last
        h += HOUR
    return out


def forecast_rows(response: Any, entity_id: str) -> dict[datetime, float]:
    """Hour start (UTC) -> degC from a ``weather.get_forecasts`` response."""
    block = response.get(entity_id) if isinstance(response, Mapping) else None
    rows = block.get("forecast") if isinstance(block, Mapping) else None
    out: dict[datetime, float] = {}
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, Mapping):
            continue
        value = row.get("temperature")
        if not isinstance(value, int | float) or isinstance(value, bool):
            continue
        try:
            start = datetime.fromisoformat(str(row.get("datetime")))
        except ValueError:
            continue
        if start.tzinfo is None:
            continue
        out[hour_start(start)] = float(value)
    return out


def _number(value: Any) -> float | None:
    try:
        result = float(value)
    except TypeError, ValueError:
        return None
    return result if math.isfinite(result) else None


class TemperatureService:
    """Hourly outdoor temperature: measured (past) and forecast (future)."""

    def __init__(self, hass: HomeAssistant, settings: HeatingSettings) -> None:
        self.hass = hass
        self.settings = settings
        self._store: Store[dict[str, Any]] = Store(hass, STORE_VERSION, STORE_KEY)
        self._kept: dict[datetime, float] = {}
        self.history: dict[datetime, float] = {}
        self.forecast: dict[datetime, float] = {}
        self.open_meteo_used = False

    @property
    def active(self) -> bool:
        """The house heats with electricity and a measured temperature is chosen."""
        return self.settings.electric and self.settings.measure is not None

    async def async_load(self) -> None:
        """Read the kept weather-entity history."""
        raw: Any = await self._store.async_load() or {}
        kept = raw.get("hours", {}) if isinstance(raw, dict) else {}
        for key, value in kept.items() if isinstance(kept, dict) else []:
            number = _number(value)
            try:
                start = datetime.fromisoformat(key)
            except ValueError:
                continue
            if number is not None and start.tzinfo is not None:
                self._kept[start] = number

    async def async_refresh(self, now: datetime) -> None:
        """Reload history and forecast; never raises (the forecast falls back to v2)."""
        try:
            await self._refresh(now)
        except Exception:
            _LOGGER.debug("Outdoor temperature unavailable", exc_info=True)
            self.history, self.forecast = {}, {}

    async def _refresh(self, now: datetime) -> None:
        if not self.active:
            self.history, self.forecast = {}, {}
            return
        start = hour_start(now) - timedelta(days=HISTORY_DAYS)
        measure, wanted = self.settings.measure, self.settings.forecast
        open_meteo: dict[datetime, float] = {}
        self.open_meteo_used = OPEN_METEO in (measure, wanted)
        if self.open_meteo_used:
            open_meteo = await self._open_meteo()
        try:
            if measure == OPEN_METEO:
                history = {t: v for t, v in open_meteo.items() if t < hour_start(now)}
            elif measure is not None and measure.startswith(f"{SENSOR_DOMAIN}."):
                history = await self._sensor_history(measure, start, now)
            elif measure is not None and measure.startswith(f"{WEATHER_DOMAIN}."):
                history = await self._weather_history(measure, start, now)
            else:
                history = {}
        except Exception:
            _LOGGER.debug("Outdoor temperature history unavailable", exc_info=True)
            history = {}
        self.history = history
        if wanted == OPEN_METEO:
            self.forecast = {t: v for t, v in open_meteo.items() if t >= hour_start(now)}
        elif wanted is not None:
            self.forecast = await self._weather_forecast(wanted)
        else:
            self.forecast = {}

    async def _open_meteo(self) -> dict[datetime, float]:
        try:
            return await async_fetch(
                async_get_clientsession(self.hass),
                self.hass.config.latitude,
                self.hass.config.longitude,
            )
        except Exception as err:  # network errors come in many types; never break the forecast
            _LOGGER.debug("Open-Meteo unavailable: %s", err)
            return {}

    async def _sensor_history(
        self, entity_id: str, start: datetime, end: datetime
    ) -> dict[datetime, float]:
        if "recorder" not in self.hass.config.components:
            return {}
        from homeassistant.components.recorder import get_instance  # noqa: PLC0415
        from homeassistant.components.recorder.statistics import (  # noqa: PLC0415
            statistics_during_period,
        )

        def _query() -> dict[datetime, float]:
            rows = statistics_during_period(
                self.hass, start, end, {entity_id}, "hour", {"temperature": "°C"}, {"mean"}
            )
            out: dict[datetime, float] = {}
            for row in rows.get(entity_id, []):
                mean = _number(row.get("mean"))
                if mean is not None:
                    out[datetime.fromtimestamp(float(row["start"]), UTC)] = mean
            return out

        result: dict[datetime, float] = await get_instance(self.hass).async_add_executor_job(_query)
        return result

    async def _weather_history(
        self, entity_id: str, start: datetime, end: datetime
    ) -> dict[datetime, float]:
        recorded: dict[datetime, float] = {}
        if "recorder" in self.hass.config.components:
            from homeassistant.components.recorder import get_instance, history  # noqa: PLC0415

            def _query() -> list[tuple[datetime, float]]:
                states = history.state_changes_during_period(
                    self.hass,
                    start,
                    end,
                    entity_id=entity_id,
                    no_attributes=False,
                    include_start_time_state=True,
                )
                samples = []
                for state in states.get(entity_id, []):
                    value = _number(state.attributes.get("temperature"))
                    if value is not None:
                        samples.append((state.last_updated, value))
                return samples

            samples = await get_instance(self.hass).async_add_executor_job(_query)
            # Only completed hours are kept; the current one is still changing.
            recorded = {
                t: v for t, v in hourly_means(samples, start, end).items() if t < hour_start(end)
            }
        cutoff = hour_start(end) - timedelta(days=KEEP_DAYS)
        self._kept = {t: v for t, v in {**self._kept, **recorded}.items() if t >= cutoff}
        self._store.async_delay_save(
            lambda: {"hours": {t.isoformat(): v for t, v in self._kept.items()}}, 10
        )
        return {t: v for t, v in self._kept.items() if t >= start}

    async def _weather_forecast(self, entity_id: str) -> dict[datetime, float]:
        try:
            response = await self.hass.services.async_call(
                "weather",  # a read: the architecture test wants the domain as a literal
                "get_forecasts",
                {"entity_id": entity_id, "type": "hourly"},
                blocking=True,
                return_response=True,
            )
        except Exception:
            _LOGGER.debug("Weather forecast unavailable for %s", entity_id, exc_info=True)
            return {}
        return forecast_rows(response, entity_id)
