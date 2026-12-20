"""Solcast client and pure helpers (D-008, D-047).

Hobbyist API (verified 2026-11-05): ``GET /rooftop_sites`` lists the user's sites,
``GET /rooftop_sites/{id}/forecasts`` returns 30-minute periods from *now* on with ``pv_estimate``
(p50), ``pv_estimate10`` and ``pv_estimate90`` in kW and ``period_end`` (UTC, 7 fraction digits).
Past periods are not returned, so the cache keeps earlier values for the rest of the day.
10 requests per UTC day per account; the key is sent as a Bearer token, never in the URL.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import math
import re
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    import aiohttp

BASE_URL: Final = "https://api.solcast.com.au"
REQUEST_TIMEOUT_S: Final = 30
FORECAST_HOURS: Final = 72
HALF_HOUR: Final = timedelta(minutes=30)
HOUR: Final = timedelta(hours=1)
# Resource ids look like "03a2-cacd-3385-227d"; anything else never reaches the URL path.
RESOURCE_ID: Final = re.compile(r"^[A-Za-z0-9-]{1,64}$")


class SolcastError(Exception):
    """Request failed (network, server, unexpected payload).

    ``answered``: Solcast answered (a status other than 429, or 200 with a bad payload), so the
    request may count against the daily limit (20.12 review: it was never counted).
    """

    def __init__(self, message: str, *, answered: bool = False) -> None:
        super().__init__(message)
        self.answered = answered


class SolcastAuthError(SolcastError):
    """The API key was rejected (401/403)."""


class SolcastRateLimitError(SolcastError):
    """429: daily limit used up or the service is busy."""


class SolcastQuotaError(SolcastRateLimitError):
    """429 with ``error_code: TooManyRequests``: the daily limit of the key is used up."""


class SolcastBusyError(SolcastRateLimitError):
    """429 without the quota code: Solcast is busy (typically at full hours), try later."""


@dataclass(frozen=True, slots=True)
class Site:
    """A rooftop site of the account."""

    resource_id: str
    name: str
    capacity_kw: float | None

    def to_dict(self) -> dict[str, Any]:
        """JSON-friendly representation (stored in the options)."""
        return {"resource_id": self.resource_id, "name": self.name, "capacity_kw": self.capacity_kw}

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> Site:
        """Inverse of ``to_dict``."""
        capacity = raw.get("capacity_kw")
        return cls(
            resource_id=str(raw["resource_id"]),
            name=str(raw.get("name") or raw["resource_id"]),
            capacity_kw=float(capacity) if capacity is not None else None,
        )


@dataclass(frozen=True, slots=True)
class Estimate:
    """PV power of one period in kW: p50, p10 and p90."""

    p50: float
    p10: float
    p90: float

    def __add__(self, other: Estimate) -> Estimate:
        return Estimate(self.p50 + other.p50, self.p10 + other.p10, self.p90 + other.p90)

    def scaled(self, factor: float) -> Estimate:
        """Multiply all three values (kW over a period -> kWh)."""
        return Estimate(self.p50 * factor, self.p10 * factor, self.p90 * factor)


ZERO: Final = Estimate(0.0, 0.0, 0.0)


def parse_forecasts(records: Iterable[Mapping[str, Any]]) -> dict[datetime, Estimate]:
    """Map half-hour period START (UTC) -> estimate in kW. Invalid records are dropped."""
    periods: dict[datetime, Estimate] = {}
    for record in records:
        try:
            end = datetime.fromisoformat(str(record["period_end"])).astimezone(UTC)
            if str(record.get("period", "PT30M")) != "PT30M":
                continue
            values = (
                float(record["pv_estimate"]),
                float(record["pv_estimate10"]),
                float(record["pv_estimate90"]),
            )
        except KeyError, TypeError, ValueError:
            continue
        if not all(math.isfinite(v) and v >= 0 for v in values):
            continue
        periods[end - HALF_HOUR] = Estimate(*values)
    return periods


def hourly_kwh(
    periods: Mapping[datetime, Estimate], start: datetime, end: datetime
) -> list[tuple[datetime, Estimate | None]]:
    """Energy per clock hour in ``[start, end)`` (UTC): sum of both halves x 0.5 h.

    None when a half is missing (unknown, never guessed as 0).
    """
    hours: list[tuple[datetime, Estimate | None]] = []
    hour = start
    while hour < end:
        first, second = periods.get(hour), periods.get(hour + HALF_HOUR)
        value = (first + second).scaled(0.5) if first is not None and second is not None else None
        hours.append((hour, value))
        hour += HOUR
    return hours


def sum_sites(per_site: Sequence[Mapping[datetime, Estimate]]) -> dict[datetime, Estimate]:
    """Total of several sites; a period counts only when every site has it."""
    if not per_site:
        return {}
    common = set(per_site[0]).intersection(*per_site[1:])
    return {period: sum((site[period] for site in per_site), ZERO) for period in common}


async def _rate_limit_error(response: aiohttp.ClientResponse) -> SolcastRateLimitError:
    """Tell "daily limit used up" from "busy, try later" by the body (as solcast_solar does)."""
    try:
        payload = await response.json(content_type=None)
    except ValueError:
        payload = None
    status = payload.get("response_status") if isinstance(payload, dict) else None
    if isinstance(status, dict) and status.get("error_code") == "TooManyRequests":
        return SolcastQuotaError("HTTP 429: daily limit used up")
    return SolcastBusyError("HTTP 429: busy")


async def _get(session: aiohttp.ClientSession, api_key: str, path: str) -> Any:
    # Imported lazily: the parsing helpers also run without aiohttp (simulator, D-148).
    import aiohttp  # noqa: PLC0415

    try:
        async with session.get(
            f"{BASE_URL}{path}",
            headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
            timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_S),
        ) as response:
            if response.status in (401, 403):
                raise SolcastAuthError(f"HTTP {response.status}")
            if response.status == 429:
                raise await _rate_limit_error(response)
            if response.status != 200:
                raise SolcastError(f"HTTP {response.status}", answered=True)
            try:
                return await response.json(content_type=None)
            except ValueError as err:
                raise SolcastError("invalid JSON", answered=True) from err
    except (aiohttp.ClientError, TimeoutError) as err:
        raise SolcastError(str(err) or type(err).__name__) from err


async def async_fetch_sites(session: aiohttp.ClientSession, api_key: str) -> list[Site]:
    """Rooftop sites of the account (used by the wizard only, D-047)."""
    payload = await _get(session, api_key, "/rooftop_sites?format=json")
    if not isinstance(payload, dict) or not isinstance(payload.get("sites"), list):
        raise SolcastError("unexpected payload")
    sites: list[Site] = []
    for raw in payload["sites"]:
        if isinstance(raw, dict) and RESOURCE_ID.match(str(raw.get("resource_id", ""))):
            capacity = raw.get("capacity")
            sites.append(
                Site(
                    resource_id=str(raw["resource_id"]),
                    name=str(raw.get("name") or raw["resource_id"]),
                    capacity_kw=float(capacity) if isinstance(capacity, int | float) else None,
                )
            )
    return sites


async def async_fetch_forecasts(
    session: aiohttp.ClientSession, api_key: str, resource_id: str
) -> dict[datetime, Estimate]:
    """Forecast periods of one site (counts against the daily limit)."""
    if not RESOURCE_ID.match(resource_id):
        raise SolcastError("invalid resource id")
    payload = await _get(
        session,
        api_key,
        f"/rooftop_sites/{resource_id}/forecasts?format=json&hours={FORECAST_HOURS}",
    )
    if not isinstance(payload, dict) or not isinstance(payload.get("forecasts"), list):
        raise SolcastError("unexpected payload", answered=True)
    return parse_forecasts(r for r in payload["forecasts"] if isinstance(r, dict))
