"""PSE RCE (rynkowa cena energii) client and pure helpers (D-039).

The API returns 15-minute prices in PLN/MWh (net). ``dtime_utc`` is the END of the quarter and is
the only reliable key: local fields break on DST days (``"02a:15"``, ``"02:00 - 03:15"``).
Prices are kept raw here (PLN/MWh, quarter resolution); conversion and the prosumer rule live in
``prices.py``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
import math
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    import aiohttp

BASE_URL: Final = "https://api.raporty.pse.pl/api/rce-pln"
QUARTER: Final = timedelta(minutes=15)
HOUR: Final = timedelta(hours=1)
QUARTERS_PER_HOUR: Final = 4
REQUEST_TIMEOUT_S: Final = 30
# Safety net against a misbehaving nextLink loop; a single day is 1-2 pages.
MAX_PAGES: Final = 10


class RceError(Exception):
    """Fetching or parsing RCE failed; callers keep their cache and retry later."""


@dataclass(frozen=True, slots=True)
class RceHour:
    """One clock hour of RCE; ``pln_mwh`` is None unless all 4 quarters are known."""

    start: datetime  # UTC
    pln_mwh: float | None
    quarters: int

    @property
    def complete(self) -> bool:
        """All four quarters present; incomplete hours never reach the planner."""
        return self.quarters == QUARTERS_PER_HOUR and self.pln_mwh is not None


def local_day_bounds(day: date, tz: tzinfo) -> tuple[datetime, datetime]:
    """UTC start and end of a local calendar day (23, 24 or 25 hours long)."""
    start = datetime.combine(day, time.min, tzinfo=tz).astimezone(UTC)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz).astimezone(UTC)
    return start, end


def expected_quarters(day: date, tz: tzinfo) -> int:
    """Return the number of quarters in a local day: 92 / 96 / 100 on DST days."""
    start, end = local_day_bounds(day, tz)
    return int((end - start) / QUARTER)


def parse_records(records: Iterable[Mapping[str, Any]]) -> dict[datetime, float]:
    """Map quarter START (UTC) -> price in PLN/MWh. Invalid records are dropped (fail-closed)."""
    quarters: dict[datetime, float] = {}
    for record in records:
        try:
            end = datetime.fromisoformat(str(record["dtime_utc"])).replace(tzinfo=UTC)
            price = float(record["rce_pln"])
        except KeyError, TypeError, ValueError:
            continue
        if not math.isfinite(price):
            continue
        quarters[end - QUARTER] = price
    return quarters


def hourly(quarters: Mapping[datetime, float], start: datetime, end: datetime) -> list[RceHour]:
    """Hours in ``[start, end)`` (UTC, hour-aligned) with the mean of their quarters."""
    hours: list[RceHour] = []
    hour = start
    while hour < end:
        prices = [
            quarters[q]
            for q in (hour + i * QUARTER for i in range(QUARTERS_PER_HOUR))
            if q in quarters
        ]
        mean = sum(prices) / len(prices) if len(prices) == QUARTERS_PER_HOUR else None
        hours.append(RceHour(start=hour, pln_mwh=mean, quarters=len(prices)))
        hour += HOUR
    return hours


def day_url(day: date) -> str:
    """First page URL for one business day."""
    query = (
        f"$filter=business_date eq '{day.isoformat()}'"
        "&$select=dtime_utc,rce_pln,business_date,publication_ts"
    )
    return f"{BASE_URL}?{query}"


async def async_fetch_day(session: aiohttp.ClientSession, day: date) -> dict[datetime, float]:
    """Fetch all quarters of one business day (follows ``nextLink`` paging)."""
    # Imported lazily: the parsing helpers above also run without aiohttp (simulator, D-148).
    import aiohttp  # noqa: PLC0415

    timeout = aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_S)
    url: str | None = day_url(day)
    records: list[Mapping[str, Any]] = []
    pages = 0
    while url is not None:
        pages += 1
        if pages > MAX_PAGES:
            raise RceError("too many pages")
        if not url.startswith(BASE_URL):
            # Never follow a link to another host with our session.
            raise RceError("unexpected nextLink")
        try:
            async with session.get(url, timeout=timeout) as response:
                if response.status != 200:
                    raise RceError(f"HTTP {response.status}")
                payload = await response.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise RceError(str(err) or type(err).__name__) from err
        if not isinstance(payload, dict) or not isinstance(payload.get("value"), list):
            raise RceError("unexpected payload")
        records.extend(r for r in payload["value"] if isinstance(r, dict))
        next_link = payload.get("nextLink")
        url = next_link if isinstance(next_link, str) and next_link else None
    return parse_records(records)
