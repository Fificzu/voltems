"""Solcast source: request budget, schedule and cache in ``Store`` (D-008, D-047).

- Budget: ``daily_budget`` requests per UTC day (Solcast's day), shared by all configured sites.
  Default 6 (VoltEMS as the only Solcast client; e.g. 4 while ``solcast_solar`` keeps 6).
  Every attempt counts.
- Schedule: ``budget // sites`` updates at equal intervals over the whole day, anchored at 04:00
  local (6 updates: 04, 08, 12, 16, 20, 00). Weather and consumption change all day, and the
  20:00 update lands right before the night planning in two-zone tariffs (D-054).
- Restart never spends requests by itself: the last fetch and the budget are persisted, and an
  update runs only for a scheduled slot that passed after the last fetch (or when there is no
  forecast at all, i.e. right after the first configuration).
- 429 stops requests until the next UTC day, 401/403 until the settings change.
- Past periods are kept from earlier fetches (the API returns only the future) for 8 days, which
  also feeds the historical accuracy.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from enum import StrEnum
import logging
from typing import Any, Final

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from ..const import DOMAIN
from .solcast import (
    Estimate,
    Site,
    SolcastAuthError,
    SolcastBusyError,
    SolcastError,
    SolcastQuotaError,
    async_fetch_forecasts,
    hourly_kwh,
    sum_sites,
)

_LOGGER = logging.getLogger(__name__)

STORAGE_KEY: Final = f"{DOMAIN}.cache_solcast"
STORAGE_VERSION: Final = 1
DEFAULT_DAILY_BUDGET: Final = 6
ANCHOR_HOUR: Final = 4
# A few minutes past the hour: Solcast answers 429 "busy" at full hours (D-069).
ANCHOR_MINUTE: Final = 7
# Retries after a "busy" 429, minutes after each failed try (checked on the 5-minute tick).
BUSY_RETRY_MINUTES: Final = (5, 10, 15, 20)
MAX_DAILY_BUDGET: Final = 50
KEEP_DAYS: Final = 8
TICK: Final = timedelta(minutes=5)
RETRY_AFTER_ERROR: Final = timedelta(minutes=30)


class SolcastStatus(StrEnum):
    """State of the source, shown in the panel."""

    OK = "ok"
    WAITING = "waiting"  # configured, no forecast yet
    AUTH_ERROR = "auth_error"
    RATE_LIMITED = "rate_limited"
    BUSY = "busy"  # 429 "try later": retrying shortly
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class SolcastSettings:
    """``entry.options[OPT_SOLCAST]``."""

    api_key: str
    sites: tuple[Site, ...]
    daily_budget: int = DEFAULT_DAILY_BUDGET

    def to_dict(self) -> dict[str, Any]:
        """JSON-friendly representation."""
        return {
            "api_key": self.api_key,
            "sites": [s.to_dict() for s in self.sites],
            "daily_budget": self.daily_budget,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> SolcastSettings:
        """Inverse of ``to_dict``; raises on malformed data."""
        budget = int(raw.get("daily_budget", DEFAULT_DAILY_BUDGET))
        if not 1 <= budget <= MAX_DAILY_BUDGET:
            raise ValueError(f"invalid daily budget: {budget}")
        return cls(
            api_key=str(raw["api_key"]),
            sites=tuple(Site.from_dict(s) for s in raw["sites"]),
            daily_budget=budget,
        )


def updates_per_day(budget: int, sites: int) -> int:
    """How many full updates (one request per site) fit into the daily budget."""
    return budget // sites if sites else 0


def slot_times(day: date, tz: tzinfo, updates: int) -> list[datetime]:
    """Return ``updates`` instants of a local day at equal intervals from 04:07 (UTC, sorted)."""
    if updates <= 0:
        return []
    step = 24 * 60 // updates  # minutes
    local = [
        datetime.combine(day, time.min, tzinfo=tz)
        + timedelta(minutes=(ANCHOR_HOUR * 60 + ANCHOR_MINUTE + i * step) % (24 * 60))
        for i in range(updates)
    ]
    return sorted(t.astimezone(UTC) for t in local)


def is_due(now: datetime, slots: Sequence[datetime], last_fetch: datetime | None) -> bool:
    """Return whether a slot passed after the last fetch (pure, for tests)."""
    if last_fetch is None:
        return True
    return any(last_fetch < slot <= now for slot in slots)


@dataclass(slots=True)
class _Budget:
    day: date  # UTC day (Solcast resets at UTC midnight)
    used: int = 0


@dataclass(slots=True)
class _State:
    periods: dict[str, dict[datetime, Estimate]] = field(default_factory=dict)  # per site
    last_fetch: datetime | None = None
    budget: _Budget | None = None
    blocked_until: datetime | None = None
    status: SolcastStatus = SolcastStatus.WAITING
    # "Busy" retries of the current update: when to try again, how often it failed, and the
    # sites already fetched in this round (only the rest is retried).
    retry_at: datetime | None = None
    busy_tries: int = 0
    round_done: set[str] = field(default_factory=set)


class SolcastSource:
    """Owns the Solcast cache and budget; notifies listeners when the forecast changes."""

    def __init__(self, hass: HomeAssistant, settings: SolcastSettings) -> None:
        self.hass = hass
        self.settings = settings
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self._state = _State()
        self._listeners: list[Callable[[], None]] = []
        self._busy = False
        self.revision = 0

    # ── persistence ─────────────────────────────────────────────────────
    async def async_load(self) -> None:
        """Restore cache and budget; a broken cache is dropped (refetched within the budget)."""
        raw = await self._store.async_load()
        if not raw:
            return
        try:
            state = _State(
                periods={
                    site: {
                        datetime.fromisoformat(start): Estimate(*map(float, values))
                        for start, values in periods.items()
                    }
                    for site, periods in raw.get("periods", {}).items()
                },
                last_fetch=_parse_dt(raw.get("last_fetch")),
                blocked_until=_parse_dt(raw.get("blocked_until")),
                retry_at=_parse_dt(raw.get("retry_at")),
                busy_tries=int(raw.get("busy_tries", 0)),
                round_done={str(site) for site in raw.get("round_done", [])},
            )
            if budget := raw.get("budget"):
                state.budget = _Budget(date.fromisoformat(budget["day"]), int(budget["used"]))
            if raw.get("key_fingerprint") != self._fingerprint():
                # Another key: forget the auth block, keep the cached forecast.
                state.blocked_until = None
            state.status = SolcastStatus.OK if state.periods else SolcastStatus.WAITING
        except KeyError, TypeError, ValueError:
            _LOGGER.warning("Solcast cache is invalid; it will be refetched")
            return
        self._state = state

    def _fingerprint(self) -> str:
        # Not the key itself: only lets us notice that the key changed.
        key = self.settings.api_key
        return f"{len(key)}:{key[-4:]}" if key else ""

    async def _async_save(self) -> None:
        s = self._state
        await self._store.async_save(
            {
                "periods": {
                    site: {
                        start.isoformat(): [e.p50, e.p10, e.p90]
                        for start, e in sorted(periods.items())
                    }
                    for site, periods in s.periods.items()
                },
                "last_fetch": s.last_fetch.isoformat() if s.last_fetch else None,
                "blocked_until": s.blocked_until.isoformat() if s.blocked_until else None,
                "retry_at": s.retry_at.isoformat() if s.retry_at else None,
                "busy_tries": s.busy_tries,
                "round_done": sorted(s.round_done),
                "budget": {"day": s.budget.day.isoformat(), "used": s.budget.used}
                if s.budget
                else None,
                "key_fingerprint": self._fingerprint(),
            }
        )

    # ── schedule ────────────────────────────────────────────────────────
    @callback
    def async_start(self) -> CALLBACK_TYPE:
        """Check now and then every tick; returns the unsubscribe callback."""
        self.hass.async_create_background_task(self.async_tick(), "voltems_solcast_tick")
        return async_track_time_interval(
            self.hass, self._scheduled, TICK, name="voltems_solcast", cancel_on_shutdown=True
        )

    async def _scheduled(self, _now: datetime) -> None:
        await self.async_tick()

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Call ``listener`` whenever the forecast changes."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    def slots(self, day: date) -> list[datetime]:
        """Update instants of a local day (UTC datetimes)."""
        n = updates_per_day(self.settings.daily_budget, len(self.settings.sites))
        return slot_times(day, dt_util.get_default_time_zone(), n)

    def _used_today(self, now: datetime) -> int:
        budget = self._state.budget
        return budget.used if budget is not None and budget.day == now.date() else 0

    def next_update(self, now: datetime | None = None) -> datetime | None:
        """Next update that can really happen (block and daily budget respected), for the panel."""
        now = now or dt_util.utcnow()
        s = self._state
        if s.retry_at is not None and s.retry_at > now:
            return s.retry_at
        earliest = now
        if s.blocked_until is not None and s.blocked_until > earliest:
            earliest = s.blocked_until
        if self._used_today(now) + len(self._pending_sites()) > self.settings.daily_budget:
            # Budget of this UTC day used up: nothing before the next UTC midnight.
            midnight = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), UTC)
            earliest = max(earliest, midnight)
        if earliest.year >= datetime.max.year:
            return None  # blocked for good (rejected key)
        local = dt_util.as_local(earliest).date()
        for day in (local, local + timedelta(days=1)):
            for slot in self.slots(day):
                if slot > earliest:
                    return slot
        return None

    async def async_tick(self) -> None:
        """Fetch when a slot is due and the budget allows; never raises."""
        if self._busy or not self.settings.sites:
            return
        self._busy = True
        try:
            now = dt_util.utcnow()
            if not self._should_fetch(now):
                return
            await self._async_fetch(now)
        finally:
            self._busy = False

    def _pending_sites(self) -> list[Site]:
        return [
            site for site in self.settings.sites if site.resource_id not in self._state.round_done
        ]

    def _should_fetch(self, now: datetime) -> bool:
        s = self._state
        if s.blocked_until is not None and now < s.blocked_until:
            return False
        if self._used_today(now) + len(self._pending_sites()) > self.settings.daily_budget:
            return False
        if s.retry_at is not None:
            return now >= s.retry_at
        local_day = dt_util.as_local(now).date()
        if not s.periods:
            return s.last_fetch is None or now - s.last_fetch >= RETRY_AFTER_ERROR
        return is_due(now, self.slots(local_day), s.last_fetch)

    async def _async_fetch(self, now: datetime) -> None:
        """One update round: every site not fetched yet in this round."""
        s = self._state
        session = async_get_clientsession(self.hass)
        if s.budget is None or s.budget.day != now.date():
            s.budget = _Budget(now.date())
        changed = False
        try:
            for site in self._pending_sites():
                key = self.settings.api_key
                fresh = await async_fetch_forecasts(session, key, site.resource_id)
                # Only answered requests count (a 429 is not counted by Solcast, D-069).
                s.budget.used += 1
                s.round_done.add(site.resource_id)
                changed |= self._merge(site.resource_id, fresh)
            s.status = SolcastStatus.OK
            s.blocked_until = None
            self._end_round()
        except SolcastAuthError:
            _LOGGER.warning("Solcast rejected the API key; forecast updates stopped")
            s.status = SolcastStatus.AUTH_ERROR
            s.blocked_until = datetime.max.replace(tzinfo=UTC)
            self._end_round()
        except SolcastQuotaError:
            _LOGGER.warning("Solcast daily limit used up (429); next try after UTC midnight")
            s.status = SolcastStatus.RATE_LIMITED
            s.budget.used = self.settings.daily_budget
            s.blocked_until = datetime.combine(
                now.date() + timedelta(days=1), datetime.min.time(), tzinfo=UTC
            )
            self._end_round()
        except SolcastBusyError:
            self._busy_retry(now)
        except SolcastError as err:
            _LOGGER.warning("Solcast update failed: %s", err)
            if err.answered:
                s.budget.used += 1  # may count against the limit: never spend over the budget
            s.status = SolcastStatus.ERROR
            self._end_round()
        s.last_fetch = now
        self._prune(now)
        await self._async_save()
        if changed:
            self.revision += 1
        for listener in list(self._listeners):
            listener()

    def _end_round(self) -> None:
        s = self._state
        s.retry_at, s.busy_tries = None, 0
        s.round_done.clear()

    def _busy_retry(self, now: datetime) -> None:
        """429 "busy": retry with growing delays, then wait for the next slot."""
        s = self._state
        if s.busy_tries < len(BUSY_RETRY_MINUTES):
            delay = timedelta(minutes=BUSY_RETRY_MINUTES[s.busy_tries])
            s.busy_tries += 1
            s.retry_at = now + delay
            s.status = SolcastStatus.BUSY
            log = _LOGGER.info if s.busy_tries == 1 else _LOGGER.debug
            log("Solcast is busy (429); retry %d in %s", s.busy_tries, delay)
            return
        _LOGGER.warning("Solcast stayed busy (429); next try at the next scheduled update")
        s.status = SolcastStatus.ERROR
        self._end_round()

    def _merge(self, site: str, fresh: Mapping[datetime, Estimate]) -> bool:
        """Replace the future with new values; earlier periods stay from previous fetches."""
        if not fresh:
            return False
        first = min(fresh)
        old = self._state.periods.get(site, {})
        merged = {p: e for p, e in old.items() if p < first} | dict(fresh)
        self._state.periods[site] = merged
        return merged != old

    def _prune(self, now: datetime) -> None:
        oldest = now - timedelta(days=KEEP_DAYS)
        for site, periods in self._state.periods.items():
            self._state.periods[site] = {p: e for p, e in periods.items() if p >= oldest}

    # ── reading ─────────────────────────────────────────────────────────
    @property
    def status(self) -> SolcastStatus:
        """Current state of the source."""
        return self._state.status

    @property
    def last_fetch(self) -> datetime | None:
        """Last attempt (successful or not)."""
        return self._state.last_fetch

    def used_today(self) -> int:
        """Return the requests spent today (UTC day)."""
        return self._used_today(dt_util.utcnow())

    def hours(self, start: datetime, end: datetime) -> list[tuple[datetime, Estimate | None]]:
        """Hourly kWh (p50/p10/p90) of all sites in ``[start, end)``; None where unknown."""
        sites = [self._state.periods.get(s.resource_id, {}) for s in self.settings.sites]
        return hourly_kwh(sum_sites(sites), start, end)


def _parse_dt(value: Any) -> datetime | None:
    return datetime.fromisoformat(value) if isinstance(value, str) and value else None
