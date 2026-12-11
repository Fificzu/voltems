"""Hourly outdoor temperature from Open-Meteo (D-133): optional, off unless chosen.

One request returns the past days (up to 92) and the forecast, for a location rounded to about
10 km. Free for non-commercial use without a key (home automation qualifies); the data are
CC BY 4.0, so the panel credits Open-Meteo.com where it shows them.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    import aiohttp

URL: Final = "https://api.open-meteo.com/v1/forecast"
REQUEST_TIMEOUT_S: Final = 20
LOCATION_DECIMALS: Final = 1  # about 11 km of latitude: no exact address leaves the house
PAST_DAYS: Final = 35  # the 28-day fit (D-133) plus margin
FORECAST_DAYS: Final = 3
SOURCE: Final = "open_meteo"  # the pseudo entity id in the heating settings


class OpenMeteoError(Exception):
    """The temperature could not be fetched (callers keep the forecast without it)."""


def rounded(latitude: float, longitude: float) -> tuple[float, float]:
    """Return the location sent to Open-Meteo."""
    return round(latitude, LOCATION_DECIMALS), round(longitude, LOCATION_DECIMALS)


def parse_hourly(payload: Any) -> dict[datetime, float]:
    """Hour start (UTC) -> degC from a response requested with ``timezone=GMT``."""
    if not isinstance(payload, dict):
        raise OpenMeteoError("unexpected payload")
    hourly = payload.get("hourly")
    if not isinstance(hourly, dict):
        raise OpenMeteoError("no hourly data")
    times, values = hourly.get("time"), hourly.get("temperature_2m")
    if not isinstance(times, list) or not isinstance(values, list) or len(times) != len(values):
        raise OpenMeteoError("hourly data malformed")
    out: dict[datetime, float] = {}
    for raw, value in zip(times, values, strict=True):
        if not isinstance(value, int | float) or isinstance(value, bool):
            continue  # null for hours the model has not produced yet
        try:
            start = datetime.fromisoformat(str(raw)).replace(tzinfo=UTC)
        except ValueError:
            continue
        out[start] = float(value)
    return out


async def async_fetch(
    session: aiohttp.ClientSession, latitude: float, longitude: float
) -> dict[datetime, float]:
    """Past ``PAST_DAYS`` and the next ``FORECAST_DAYS`` days of hourly temperature."""
    # Imported lazily: the parsing helpers also run without aiohttp (simulator, D-148).
    import aiohttp  # noqa: PLC0415

    lat, lon = rounded(latitude, longitude)
    params = {
        "latitude": str(lat),
        "longitude": str(lon),
        "hourly": "temperature_2m",
        "timezone": "GMT",
        "past_days": str(PAST_DAYS),
        "forecast_days": str(FORECAST_DAYS),
    }
    try:
        async with session.get(
            URL, params=params, timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_S)
        ) as response:
            if response.status != 200:
                raise OpenMeteoError(f"HTTP {response.status}")
            payload = await response.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError) as err:
        raise OpenMeteoError(str(err) or type(err).__name__) from err
    return parse_hourly(payload)
