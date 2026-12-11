"""PV forecast for the simulator: Open-Meteo irradiance, or a clear-sky model for manual weather.

The integration takes PV from Solcast, which needs the user's API key; the simulator has none, so
it turns the tilted-plane irradiance (GTI) of a few Open-Meteo weather models into kWh per hour.
The spread between the models gives p10 and p90, the median p50.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
import math
import statistics
from typing import Any, Final

from custom_components.voltems.data.solcast import Estimate

PERFORMANCE_RATIO: Final = 0.85  # inverter, wiring, soiling, mismatch
TEMP_COEFF: Final = 0.004  # power loss per °C above 25 °C cell temperature
NOCT_RISE: Final = 25.0  # cell warming at 800 W/m²
HOUR: Final = timedelta(hours=1)
# Manual weather: share of the clear-sky energy and the p10/p90 band around it.
WEATHER_FACTOR: Final = {"sunny": 1.0, "variable": 0.55, "cloudy": 0.2}
BAND: Final = (0.7, 1.12)


def kwh(gti_w_m2: float, kwp: float, temperature_c: float | None) -> float:
    """Energy of one hour from its mean tilted-plane irradiance."""
    if gti_w_m2 <= 0 or kwp <= 0:
        return 0.0
    cell = (temperature_c if temperature_c is not None else 15.0) + gti_w_m2 / 800 * NOCT_RISE
    derate = 1 - TEMP_COEFF * max(0.0, cell - 25.0)
    return gti_w_m2 / 1000 * kwp * PERFORMANCE_RATIO * derate


def _models(
    hourly: Mapping[str, Any], prefix: str, model: str | None = None
) -> list[list[float | None]]:
    """Series of ``prefix`` for every model (or only ``model``) in a multi-model response."""
    keys = sorted(k for k in hourly if k == prefix or k.startswith(f"{prefix}_"))
    if model is not None:
        keys = [k for k in keys if k == f"{prefix}_{model}"]
    return [[_num(v) for v in hourly[k]] for k in keys if isinstance(hourly[k], list)]


def _num(value: Any) -> float | None:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def from_open_meteo(
    payload: Mapping[str, Any], kwp: float, model: str | None = None
) -> dict[datetime, Estimate]:
    """Hour start (UTC) -> PV estimate from a ``timezone=GMT`` Open-Meteo response.

    ``model`` takes one weather model's irradiance only (the simulator's "measured" PV).

    Radiation values are means over the PRECEDING hour, so the value stamped 11:00 belongs to
    the hour starting 10:00. Hours without any model value are left out (unknown, not zero).
    """
    hourly = payload.get("hourly")
    if not isinstance(hourly, Mapping) or not isinstance(hourly.get("time"), list):
        return {}
    times = [datetime.fromisoformat(f"{t}+00:00") for t in hourly["time"]]
    gti = _models(hourly, "global_tilted_irradiance", model)
    temps = _models(hourly, "temperature_2m")
    out: dict[datetime, Estimate] = {}
    for i, stamp in enumerate(times):
        temp_values = [v for t in temps if i < len(t) and (v := t[i]) is not None]
        temp = statistics.fmean(temp_values) if temp_values else None
        values = sorted(kwh(v, kwp, temp) for g in gti if i < len(g) and (v := g[i]) is not None)
        if not values:
            continue
        p50 = statistics.median(values)
        if len(values) == 1:
            p10, p90 = p50 * BAND[0], p50 * BAND[1]
        else:
            p10, p90 = values[0], values[-1]
        out[stamp - HOUR] = Estimate(p50=round(p50, 3), p10=round(p10, 3), p90=round(p90, 3))
    return out


def temperatures(payload: Mapping[str, Any]) -> dict[datetime, float]:
    """Hour (UTC) -> air temperature, mean of the models (instantaneous values, no shift)."""
    hourly = payload.get("hourly")
    if not isinstance(hourly, Mapping) or not isinstance(hourly.get("time"), list):
        return {}
    times = [datetime.fromisoformat(f"{t}+00:00") for t in hourly["time"]]
    series = _models(hourly, "temperature_2m")
    out: dict[datetime, float] = {}
    for i, stamp in enumerate(times):
        values = [v for s in series if i < len(s) and (v := s[i]) is not None]
        if values:
            out[stamp] = statistics.fmean(values)
    return out


def _sun(moment: datetime, latitude: float, longitude: float) -> tuple[float, float]:
    """(elevation, azimuth from south, west positive) in radians at ``moment`` (UTC)."""
    day = moment.timetuple().tm_yday
    hours = moment.hour + moment.minute / 60
    gamma = 2 * math.pi / 365 * (day - 1 + (hours - 12) / 24)
    decl = (
        0.006918
        - 0.399912 * math.cos(gamma)
        + 0.070257 * math.sin(gamma)
        - 0.006758 * math.cos(2 * gamma)
        + 0.000907 * math.sin(2 * gamma)
    )
    eqtime = 229.18 * (
        0.000075
        + 0.001868 * math.cos(gamma)
        - 0.032077 * math.sin(gamma)
        - 0.014615 * math.cos(2 * gamma)
        - 0.040849 * math.sin(2 * gamma)
    )
    solar_minutes = hours * 60 + eqtime + 4 * longitude
    hour_angle = math.radians(solar_minutes / 4 - 180)
    lat = math.radians(latitude)
    sin_el = math.sin(lat) * math.sin(decl) + math.cos(lat) * math.cos(decl) * math.cos(hour_angle)
    elevation = math.asin(max(-1.0, min(1.0, sin_el)))
    azimuth = math.atan2(
        math.sin(hour_angle),
        math.cos(hour_angle) * math.sin(lat) - math.tan(decl) * math.cos(lat),
    )
    return elevation, azimuth


def clear_sky_gti(
    moment: datetime, latitude: float, longitude: float, tilt: float, azimuth: float
) -> float:
    """Clear-sky irradiance on the panel plane (W/m²) at ``moment`` (UTC)."""
    elevation, sun_az = _sun(moment, latitude, longitude)
    if elevation <= 0:
        return 0.0
    air_mass = 1 / (math.sin(elevation) + 0.50572 * (math.degrees(elevation) + 6.07995) ** -1.6364)
    dni = 1353 * 0.7 ** (air_mass**0.678)
    dhi = 0.1 * dni
    beta, gamma = math.radians(tilt), math.radians(azimuth)
    cos_incidence = math.sin(elevation) * math.cos(beta) + math.cos(elevation) * math.sin(
        beta
    ) * math.cos(sun_az - gamma)
    return float(max(0.0, dni * max(cos_incidence, 0.0) + dhi * (1 + math.cos(beta)) / 2))


def clear_sky(  # noqa: PLR0913 - explicit inputs of a pure function
    hours: Sequence[datetime],
    *,
    latitude: float,
    longitude: float,
    tilt: float,
    azimuth: float,
    kwp: float,
    weather: str,
    temperatures_c: Mapping[datetime, float] | None = None,
) -> dict[datetime, Estimate]:
    """Hour start (UTC) -> PV estimate for manual weather (sunny, variable, cloudy)."""
    factor = WEATHER_FACTOR.get(weather, 1.0)
    out: dict[datetime, Estimate] = {}
    for start in hours:
        # Mean of the hour from three samples (start, middle, end).
        samples = [
            clear_sky_gti(start + timedelta(minutes=m), latitude, longitude, tilt, azimuth)
            for m in (5, 30, 55)
        ]
        gti = statistics.fmean(samples) * factor
        temp = (temperatures_c or {}).get(start)
        p50 = kwh(gti, kwp, temp)
        out[start.astimezone(UTC)] = Estimate(
            p50=round(p50, 3), p10=round(p50 * BAND[0], 3), p90=round(p50 * BAND[1], 3)
        )
    return out
