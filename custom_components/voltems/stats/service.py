"""Statistics service (E7, D-079): settle closed hours into a Store, backfill, live today.

Every hour at :15 (long-term statistics of the past hour are compiled by then) the closed hours
of today and of the recent days still incomplete are settled with the prices known now, which
are then frozen. On start, days since ``BACKFILL_FROM`` (or the first statistics) that were
never settled are backfilled in the background: kWh from the recorder, RCE from PSE (one day
every few seconds), BUY by today's tariff; such days are marked ``backfilled``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from datetime import date, datetime, timedelta, tzinfo
import logging
from typing import Any, Final

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from ..adapter.mapping import InverterMapping
from ..const import PRICE_TZ
from ..data.price_service import PriceService
from ..data.rce import RceError, async_fetch_day, hourly, local_day_bounds
from .model import (
    HOUR,
    DayRecord,
    HourRecord,
    Period,
    Summary,
    aggregate,
    build_day,
    closed_before,
    day_complete,
    day_hours,
)
from .source import async_counter_changes, async_first_day

_LOGGER = logging.getLogger(__name__)

STORAGE_KEY: Final = "voltems.stats"
STORAGE_VERSION: Final = 1
SAVE_DELAY: Final = 10
SETTLE_MINUTE: Final = 15
SETTLE_DELAY: Final = timedelta(minutes=SETTLE_MINUTE)
RECHECK_DAYS: Final = 7  # incomplete days are retried this long (late RCE, recorder gaps)
BACKFILL_FROM: Final = date(2026, 1, 1)
PSE_PAUSE: Final = 2.0  # seconds between PSE requests while backfilling
BACKFILL_GRACE: Final = timedelta(hours=2)  # a day first settled later than this is backfilled
COUNTER_FIELDS: Final = (
    "grid_import_energy",
    "grid_export_energy",
    "pv_energy",
    "load_energy",
    "battery_charge_energy",
    "battery_discharge_energy",
)

type Prices = dict[datetime, tuple[float | None, float | None]]


class StatsService:
    """Owns the settled days; read by ``voltems/stats/get``."""

    def __init__(self, hass: HomeAssistant, mapping: InverterMapping, prices: PriceService) -> None:
        self.hass = hass
        self.prices = prices
        fields = mapping.fields
        self.ids: tuple[str | None, ...] = tuple(
            f.entity_id if (f := fields.get(name)) is not None else None for name in COUNTER_FIELDS
        )
        self.days: dict[date, DayRecord] = {}
        self.revision = 0
        self.backfill_total = 0
        self.backfill_done = 0
        self.backfill_running = False
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self._lock = asyncio.Lock()
        self._listeners: list[Callable[[], None]] = []

    @property
    def _tz(self) -> tzinfo:
        return PRICE_TZ  # settled like the prices: Polish days

    # ── storage ────────────────────────────────────────────────────────

    async def async_load(self) -> None:
        """Restore settled days; a broken day is dropped (settled again), never trusted."""
        raw = await self._store.async_load() or {}
        for key, value in dict(raw.get("days", {})).items():
            try:
                self.days[date.fromisoformat(key)] = DayRecord.from_dict(value)
            except KeyError, TypeError, ValueError:
                _LOGGER.warning("Stored statistics of %s are invalid; settling again", key)

    def _as_dict(self) -> dict[str, Any]:
        return {"days": {d.isoformat(): r.to_dict() for d, r in sorted(self.days.items())}}

    async def async_flush(self) -> None:
        """Write pending changes now (entry unload)."""
        await self._store.async_save(self._as_dict())

    # ── lifecycle ──────────────────────────────────────────────────────

    @callback
    def async_start(self) -> CALLBACK_TYPE:
        """Settle every hour and start the backfill; returns the unsubscribe callback."""
        unsub = async_track_time_change(self.hass, self._hourly, minute=SETTLE_MINUTE, second=30)
        task = self.hass.async_create_background_task(self.async_backfill(), "voltems_stats")

        @callback
        def _stop() -> None:
            unsub()
            task.cancel()

        return _stop

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Call ``listener`` when settled data changes."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    async def _hourly(self, _now: datetime) -> None:
        await self.async_settle()

    # ── settlement ─────────────────────────────────────────────────────

    def _due(self, day: date, today: date) -> bool:
        record = self.days.get(day)
        if record is None:
            return True
        recent = day >= today - timedelta(days=RECHECK_DAYS)
        return recent and not day_complete(record, len(day_hours(day, self._tz)))

    async def async_settle(self, now: datetime | None = None) -> None:
        """Settle today and the recent incomplete days (prices from the RCE cache only)."""
        now = now or dt_util.utcnow()
        today = now.astimezone(self._tz).date()
        days = [today - timedelta(days=n) for n in range(RECHECK_DAYS, -1, -1)]
        async with self._lock:
            changed = False
            for day in days:
                if self._due(day, today):
                    changed |= await self._async_settle_day(day, now, fetch=False)
        if changed:
            self._changed()

    async def async_backfill(self, now: datetime | None = None) -> None:
        """Settle every never-settled day since the first statistics (RCE from PSE)."""
        now = now or dt_util.utcnow()
        await self.async_settle(now)
        import_id = self.ids[0]
        if import_id is None:
            return
        first = await async_first_day(self.hass, import_id, BACKFILL_FROM, self._tz)
        if first is None:
            return
        today = now.astimezone(self._tz).date()
        days = [
            first + timedelta(days=n)
            for n in range((today - first).days)
            if (first + timedelta(days=n)) not in self.days
        ]
        self.backfill_total, self.backfill_done = len(days), 0
        if not days:
            return
        _LOGGER.info("Backfilling statistics of %s days since %s", len(days), first)
        self.backfill_running = True
        try:
            for day in days:
                async with self._lock:
                    fetched = await self._async_settle_day(day, now, fetch=True)
                self.backfill_done += 1
                self._changed()
                if fetched:
                    await asyncio.sleep(PSE_PAUSE)
        finally:
            self.backfill_running = False
            self._changed()

    async def _async_settle_day(self, day: date, now: datetime, *, fetch: bool) -> bool:
        """Settle one day; True when the stored record changed (or PSE was asked, backfill)."""
        tz = self._tz
        starts = day_hours(day, tz)
        cutoff = closed_before(now, SETTLE_DELAY)
        if starts[0] + HOUR > cutoff:
            return False
        end = min(starts[-1] + HOUR, cutoff)
        changes = await async_counter_changes(self.hass, self.ids, starts[0], end)
        if not changes:
            return False  # no recorder or no statistics yet: nothing to settle, retried later
        prices, asked = await self._async_prices(day, fetch=fetch)
        previous = self.days.get(day)
        day_end = starts[-1] + HOUR
        record = build_day(
            starts,
            cutoff,
            changes,
            prices,
            previous,
            backfilled=now - day_end > BACKFILL_GRACE,
        )
        if record == previous:
            return asked
        self.days[day] = record
        self._store.async_delay_save(self._as_dict, SAVE_DELAY)
        return True

    async def _async_prices(self, day: date, *, fetch: bool) -> tuple[Prices, bool]:
        """Hour prices of a day; outside the RCE cache SELL comes from PSE when ``fetch``."""
        if not fetch or self.prices.rce.is_complete(day):
            rows = self.prices.day(day)
            return {r.start: (r.buy_final_pln_kwh, r.sell_final_pln_kwh) for r in rows}, False
        try:
            quarters = await async_fetch_day(async_get_clientsession(self.hass), day)
        except RceError as err:
            _LOGGER.debug("RCE of %s for statistics unavailable: %s", day, err)
            quarters = {}
        start, end = local_day_bounds(day, self._tz)
        rows = self.prices.price_rce(hourly(quarters, start, end))
        return {r.start: (r.buy_final_pln_kwh, r.sell_final_pln_kwh) for r in rows}, True

    def _changed(self) -> None:
        self.revision += 1
        for listener in list(self._listeners):
            listener()

    # ── reading ────────────────────────────────────────────────────────

    async def async_summary(
        self, period: Period, anchor: date, now: datetime | None = None
    ) -> Summary:
        """Statistics of a period; today's and yesterday's open hours from 5-minute data."""
        now = now or dt_util.utcnow()
        tz = self._tz
        today = now.astimezone(tz).date()
        days: Mapping[date, DayRecord] = self.days
        live = await self._async_live(now, today)
        if live:
            days = {**self.days, **live}
        since = min(self.days) if self.days else None
        return aggregate(days, period, anchor, today=today, tz=tz, since=since)

    async def async_recent_days(
        self, days: int, now: datetime | None = None
    ) -> list[list[HourRecord]]:
        """Hours of the last ``days`` days (oldest first, today last) up to now.

        Settled hours, then the open ones from 5-minute data: the planner must see a grid
        charge or a sale of the last hour too; settled hours alone lag up to 75 min (D-087).
        Each day lists its local hours from midnight (a day without a record is empty).
        """
        now = now or dt_util.utcnow()
        today = now.astimezone(self._tz).date()
        merged: Mapping[date, DayRecord] = {**self.days, **await self._async_live(now, today)}
        result: list[list[HourRecord]] = []
        for back in range(days - 1, -1, -1):
            record = merged.get(today - timedelta(days=back))
            result.append(list(record.hours) if record is not None else [])
        return result

    async def _async_live(self, now: datetime, today: date) -> dict[date, DayRecord]:
        """Unsettled closed-or-running hours of yesterday and today (not stored)."""
        tz = self._tz
        until = now.replace(minute=0, second=0, microsecond=0) + HOUR
        live: dict[date, DayRecord] = {}
        for day in (today - timedelta(days=1), today):
            starts = day_hours(day, tz)
            record = self.days.get(day)
            settled = len(record.hours) if record is not None else 0
            if settled >= len(starts) or starts[settled] >= until:
                continue
            changes = await async_counter_changes(
                self.hass, self.ids, starts[settled], min(until, starts[-1] + HOUR), "5minute"
            )
            prices, _ = await self._async_prices(day, fetch=False)
            live[day] = build_day(starts, until, changes, prices, record, backfilled=False)
        return live

    def backfill_status(self) -> dict[str, Any]:
        """Progress of the backfill for the panel."""
        return {
            "running": self.backfill_running,
            "done": self.backfill_done,
            "total": self.backfill_total,
            "first": min(self.days).isoformat() if self.days else None,
        }
