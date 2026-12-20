"""Tariff and forecast settings shared by the options flow and the panel (D-080).

Both front doors validate through these functions, so there is one set of rules. Battery
settings use ``setup_logic.parse_battery``.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import math
import re
from typing import Any, Final

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .data.dynamic_price import hourly_prices
from .data.heating import SENSOR_DOMAIN, WEATHER_DOMAIN, Candidate, rank_measure, suggest
from .data.open_meteo import SOURCE as OPEN_METEO
from .data.solcast import SolcastAuthError, SolcastError, async_fetch_sites
from .data.solcast_source import MAX_DAILY_BUDGET, SolcastSettings


@dataclass(frozen=True, slots=True)
class SolcastResult:
    """Outcome of the forecast form: settings (None = no Solcast) or an i18n error key."""

    settings: SolcastSettings | None
    error: str | None = None


async def async_solcast_settings(
    hass: HomeAssistant,
    current: SolcastSettings | None,
    *,
    api_key: str,
    daily_budget: int,
    disable: bool,
) -> SolcastResult:
    """Validate the forecast form; a new key is checked with Solcast and its sites detected.

    An empty key keeps the stored one (keys are never shown back, D-047).
    """
    key = api_key.strip()
    if not 1 <= daily_budget <= MAX_DAILY_BUDGET:
        return SolcastResult(current, "solcast_invalid_budget")
    if disable or (not key and current is None):
        return SolcastResult(None)
    if not key and current is not None:
        if daily_budget < len(current.sites):
            return SolcastResult(current, "solcast_budget_below_sites")
        return SolcastResult(replace(current, daily_budget=daily_budget))
    try:
        sites = await async_fetch_sites(async_get_clientsession(hass), key)
    except SolcastAuthError:
        return SolcastResult(current, "solcast_invalid_auth")
    except SolcastError:
        return SolcastResult(current, "solcast_cannot_connect")
    if not sites:
        return SolcastResult(current, "solcast_no_sites")
    # One update asks once per site: a smaller budget never fetched and stayed "waiting"
    # without a word (20.12 review).
    if daily_budget < len(sites):
        return SolcastResult(current, "solcast_budget_below_sites")
    return SolcastResult(
        SolcastSettings(api_key=key, sites=tuple(sites), daily_budget=daily_budget)
    )


_SELL_SENSOR: Final = re.compile(r"(^|[._])(sell|sprzedaz)([._]|$)", re.IGNORECASE)


def is_sell_sensor(entity_id: str) -> bool:
    """Tell whether a sensor carries sell prices (e.g. ``sensor.pstryk_json_sell``), not BUY."""
    return _SELL_SENSOR.search(entity_id) is not None


def dynamic_price_candidates(hass: HomeAssistant) -> list[dict[str, str]]:
    """Sensors whose attributes carry hourly prices (offered as the dynamic price entity).

    Buy sensors first, sell sensors last (each by name), so a sell sensor is not picked by
    mistake (ha_Pstryk exposes both, D-056).
    """
    found = [
        {"entity_id": state.entity_id, "name": state.name}
        for state in hass.states.async_all("sensor")
        if hourly_prices(state.attributes)
    ]
    return sorted(found, key=lambda c: (is_sell_sensor(c["entity_id"]), c["name"].lower()))


def temperature_candidates(hass: HomeAssistant) -> dict[str, Any]:
    """Outdoor temperature sources (D-133): measure (sensors with statistics, weather), forecast.

    Only sensors with ``state_class: measurement`` have long-term statistics, i.e. history.
    """
    sensors = [
        Candidate(state.entity_id, state.name, _number(state.state))
        for state in hass.states.async_all(SENSOR_DOMAIN)
        if state.attributes.get("device_class") == "temperature"
        and state.attributes.get("state_class") == "measurement"
    ]
    weather = sorted(
        (
            Candidate(state.entity_id, state.name, _number(state.attributes.get("temperature")))
            for state in hass.states.async_all(WEATHER_DOMAIN)
        ),
        key=lambda c: c.name.lower(),
    )
    measure = rank_measure([*sensors, *weather])
    suggested_measure, suggested_forecast = suggest(measure, weather)
    # Opt-in, last on both lists and never suggested: a connection outside HA (D-133).
    open_meteo = Candidate(OPEN_METEO, "Open-Meteo", None)
    return {
        "measure": [c.to_dict() for c in [*measure, open_meteo]],
        "forecast": [c.to_dict() for c in [*weather, open_meteo]],
        "suggested": {"measure": suggested_measure, "forecast": suggested_forecast},
    }


def _number(value: Any) -> float | None:
    try:
        result = float(value)
    except TypeError, ValueError:
        return None
    return result if math.isfinite(result) else None
