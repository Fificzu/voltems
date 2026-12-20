"""RCE source: cache in ``Store``, fetch schedule and backoff (D-039).

- today: on start, while incomplete every 15 min, then refreshed every 6 h;
- tomorrow: from 13:30 local every 15 min until complete (published around 13:40-14:10);
- the last 7 days are kept (backfilled once) for the planner's estimate when tomorrow is missing;
- errors back off per day (5 min doubling up to 60 min). The cache survives restarts.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, tzinfo
import logging
from typing import Any, Final

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from ..const import DOMAIN, PRICE_TZ
from .rce import RceError, RceHour, async_fetch_day, expected_quarters, hourly, local_day_bounds

_LOGGER = logging.getLogger(__name__)

STORAGE_KEY: Final = f"{DOMAIN}.cache_rce"
STORAGE_VERSION: Final = 1

TICK: Final = timedelta(minutes=5)
RETRY_INCOMPLETE: Final = timedelta(minutes=15)
REFRESH_COMPLETE: Final = timedelta(hours=6)
TOMORROW_FROM: Final = time(13, 30)
HISTORY_DAYS: Final = 7
BACKOFF_START: Final = timedelta(minutes=5)
BACKOFF_MAX: Final = timedelta(minutes=60)
MAX_FETCHES_PER_TICK: Final = 3


@dataclass(slots=True)
class DayState:
    """Cache entry for one business day."""

    quarters: dict[datetime, float] = field(default_factory=dict)
    expected: int = 96
    fetched_at: datetime | None = None
    # Not persisted: attempts and failures restart from zero after an HA restart.
    attempted_at: datetime | None = None
    failures: int = 0

    @property
    def complete(self) -> bool:
        """All quarters of the local day are known."""
        return len(self.quarters) >= self.expected

    def to_dict(self) -> dict[str, Any]:
        """Return the persisted form (raw PLN/MWh per quarter start)."""
        return {
            "expected": self.expected,
            "fetched_at": self.fetched_at.isoformat() if self.fetched_at else None,
            "quarters": [[q.isoformat(), price] for q, price in sorted(self.quarters.items())],
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> DayState:
        """Inverse of ``to_dict``; raises on malformed data."""
        fetched = raw.get("fetched_at")
        return cls(
            quarters={datetime.fromisoformat(s): float(p) for s, p in raw["quarters"]},
            expected=int(raw["expected"]),
            fetched_at=datetime.fromisoformat(fetched) if fetched else None,
        )


def backoff(failures: int) -> timedelta:
    """Delay after ``failures`` consecutive errors (0 -> none)."""
    if failures <= 0:
        return timedelta(0)
    delay: timedelta = BACKOFF_START * (2 ** (failures - 1))
    return min(delay, BACKOFF_MAX)


def due_days(now: datetime, tz: tzinfo, days: Mapping[date, DayState]) -> list[date]:
    """Return the business days to fetch now, most important first (pure, for tests)."""
    local = now.astimezone(tz)
    today = local.date()
    candidates = [today]
    if local.time() >= TOMORROW_FROM:
        candidates.append(today + timedelta(days=1))
    candidates.extend(today - timedelta(days=n) for n in range(1, HISTORY_DAYS + 1))
    return [day for day in candidates if _is_due(days.get(day), now, is_today=day == today)]


def _is_due(state: DayState | None, now: datetime, *, is_today: bool) -> bool:
    if state is None:
        return True
    stale_today = is_today and state.complete and not _fresh(state, now)
    if state.attempted_at is None:
        # First look in this run (state restored from the cache).
        return not state.complete or stale_today
    since = now - state.attempted_at
    if since < backoff(state.failures):
        return False
    if state.failures:
        return True
    if not state.complete:
        return since >= RETRY_INCOMPLETE
    return stale_today


def _fresh(state: DayState, now: datetime) -> bool:
    return state.fetched_at is not None and now - state.fetched_at < REFRESH_COMPLETE


class RceSource:
    """Owns the RCE cache; notifies listeners when prices change."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self._days: dict[date, DayState] = {}
        self._listeners: list[Callable[[], None]] = []
        self._busy = False

    @property
    def _tz(self) -> tzinfo:
        return PRICE_TZ  # PSE publishes Polish days (D-039)

    async def async_load(self) -> None:
        """Restore the cache; a broken cache is dropped (refetched), never trusted partially."""
        raw = await self._store.async_load()
        if not raw:
            return
        try:
            self._days = {
                date.fromisoformat(day): DayState.from_dict(state)
                for day, state in raw.get("days", {}).items()
            }
        except KeyError, TypeError, ValueError:
            _LOGGER.warning("RCE cache is invalid; it will be refetched")
            self._days = {}

    @callback
    def async_start(self) -> CALLBACK_TYPE:
        """Run now and then every tick; returns the unsubscribe callback."""
        self.hass.async_create_background_task(self.async_tick(), "voltems_rce_tick")
        return async_track_time_interval(
            self.hass, self._scheduled_tick, TICK, name="voltems_rce", cancel_on_shutdown=True
        )

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Call ``listener`` whenever cached prices change."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    async def _scheduled_tick(self, _now: datetime) -> None:
        await self.async_tick()

    async def async_tick(self) -> None:
        """Fetch whatever is due; never raises (errors are logged and backed off)."""
        if self._busy:
            return
        self._busy = True
        try:
            now = dt_util.utcnow()
            results = [
                await self._async_fetch(day, now)
                for day in due_days(now, self._tz, self._days)[:MAX_FETCHES_PER_TICK]
            ]
            changed = any(r is True for r in results)
            pruned = self._prune(now)
            if pruned or any(r is not None for r in results):
                await self._store.async_save(self._as_dict())
            if changed or pruned:
                for listener in list(self._listeners):
                    listener()
        finally:
            self._busy = False

    async def _async_fetch(self, day: date, now: datetime) -> bool | None:
        """Fetch one day: True = prices changed, False = same, None = nothing fetched."""
        state = self._days.setdefault(day, DayState(expected=expected_quarters(day, self._tz)))
        state.attempted_at = now
        try:
            quarters = await async_fetch_day(async_get_clientsession(self.hass), day)
        except RceError as err:
            state.failures += 1
            log = _LOGGER.warning if state.failures == 1 else _LOGGER.debug
            log("RCE for %s unavailable: %s (retry in %s)", day, err, backoff(state.failures))
            return None
        state.failures = 0
        if not quarters:
            return None  # not published yet
        start, end = local_day_bounds(day, self._tz)
        fetched = {q: p for q, p in quarters.items() if start <= q < end}
        # A partial answer never drops cached quarters (20.12 review: it overwrote a complete
        # day); a quarter PSE sends again replaces the cached one.
        quarters = {**state.quarters, **fetched}
        changed = quarters != state.quarters
        state.quarters = quarters
        state.fetched_at = now
        return changed

    def _prune(self, now: datetime) -> bool:
        oldest = now.astimezone(self._tz).date() - timedelta(days=HISTORY_DAYS)
        stale = [day for day in self._days if day < oldest]
        for day in stale:
            del self._days[day]
        return bool(stale)

    def _as_dict(self) -> dict[str, Any]:
        return {
            "days": {
                day.isoformat(): state.to_dict()
                for day, state in sorted(self._days.items())
                if state.quarters
            }
        }

    def hours(self, day: date) -> list[RceHour]:
        """Hourly RCE for a local day; hours without all 4 quarters are incomplete."""
        start, end = local_day_bounds(day, self._tz)
        state = self._days.get(day)
        return hourly(state.quarters if state else {}, start, end)

    def quarters(self, day: date) -> dict[datetime, float]:
        """Raw quarters (start UTC -> PLN/MWh) of a local day."""
        state = self._days.get(day)
        return dict(state.quarters) if state else {}

    def is_complete(self, day: date) -> bool:
        """All quarters of the day are cached."""
        state = self._days.get(day)
        return state is not None and state.complete
