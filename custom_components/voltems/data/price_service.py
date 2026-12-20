"""Runtime price service: RCE cache + tariff catalog + user settings -> hourly price rows.

Listeners (sensors, panel signal) are notified when RCE changes and at every full hour, so the
"current price" moves on even when nothing else changes.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
import logging
from typing import Any, Final

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_change,
    async_track_time_interval,
)
from homeassistant.util import dt as dt_util

from ..const import (
    DOMAIN,
    ISSUE_CATALOG_OUTDATED,
    OPT_DYNAMIC,
    OPT_SELL,
    OPT_TARIFF,
    PRICE_TZ,
)
from ..payloads import TariffInfo, tariff_info
from .dynamic_price import DynamicSettings, hourly_prices
from .money import TodayMoney, async_hourly_flows, reconcile, settle
from .prices import PriceHour, PricingContext, SellSettings, price_hours
from .rce import RceHour
from .rce_source import RceSource
from .tariffs import (
    Catalog,
    CatalogError,
    ResolvedTariff,
    TariffSelection,
    load_catalog,
    resolve,
)

_LOGGER = logging.getLogger(__name__)

CATALOG_KEY: Final = f"{DOMAIN}_catalog"
MONEY_REFRESH: Final = timedelta(minutes=5)


async def async_get_catalog(hass: HomeAssistant) -> Catalog | None:
    """Built-in catalog, loaded once per HA run; None when it is broken (BUY stays unknown)."""
    if CATALOG_KEY in hass.data:
        cached: Catalog | None = hass.data[CATALOG_KEY]
        return cached
    try:
        catalog: Catalog | None = await hass.async_add_executor_job(load_catalog)
    except (CatalogError, OSError) as err:
        _LOGGER.error("Tariff catalog unusable, buy prices disabled: %s", err)
        catalog = None
    hass.data[CATALOG_KEY] = catalog
    return catalog


def selection_from_options(options: Mapping[str, Any]) -> TariffSelection | None:
    """Return the stored tariff selection; None when missing or invalid."""
    raw = options.get(OPT_TARIFF)
    if not raw:
        return None
    try:
        return TariffSelection.from_dict(raw)
    except KeyError, TypeError, ValueError:
        _LOGGER.warning("Stored tariff selection is invalid; choose the tariff again")
        return None


# How long dynamic prices dropped by their source are kept (memory only: a restart forgets them).
DYNAMIC_KEEP: Final = timedelta(days=2)


@dataclass(frozen=True, slots=True)
class MoneySources:
    """Inputs of today's money (D-045)."""

    # (grid import, grid export) total counters, for 5-minute statistics.
    energy_ids: tuple[str, str]
    # Inverter daily counters (import, export) used to trim the statistics (D-035).
    day_totals: Callable[[], tuple[float | None, float | None]] | None = None


class PriceService:
    """Prices for the panel, the sensors and (later) the planner: one source of truth."""

    def __init__(
        self,
        hass: HomeAssistant,
        rce: RceSource,
        catalog: Catalog | None,
        options: Mapping[str, Any],
        money: MoneySources | None = None,
    ) -> None:
        self.hass = hass
        self.rce = rce
        self.catalog = catalog
        self.selection = selection_from_options(options)
        self.sell = SellSettings.from_dict(options.get(OPT_SELL))
        self.dynamic: DynamicSettings | None = None
        if raw_dynamic := options.get(OPT_DYNAMIC):
            try:
                self.dynamic = DynamicSettings.from_dict(raw_dynamic)
            except KeyError, TypeError, ValueError:
                _LOGGER.warning("Stored dynamic price settings are invalid; configure them again")
        self.tariff: ResolvedTariff | None = (
            resolve(catalog, self.selection)
            if catalog is not None and self.selection is not None
            else None
        )
        if self.selection is not None and catalog is not None and self.tariff is None:
            _LOGGER.warning("Tariff %s is not in the catalog; buy prices disabled", self.selection)
        # Bumped whenever cached prices change; the panel refetches rows when it moves.
        self.revision = 0
        self._listeners: list[Callable[[], None]] = []
        self._money = money
        self.today_money: TodayMoney | None = None
        self._money_listeners: list[Callable[[], None]] = []
        # Dynamic prices seen so far: at midnight the source drops yesterday, while the
        # statistics settle 23:00 at 00:15 (20.12 review: BUY unknown, retried for 7 days).
        self._dynamic_seen: dict[datetime, float] = {}

    @property
    def configured(self) -> bool:
        """BUY prices can be computed (a valid tariff, or an all-in dynamic price entity)."""
        if self.dynamic is not None and self.dynamic.role == "all_in":
            return True
        return self.tariff is not None

    @callback
    def async_start(self) -> CALLBACK_TYPE:
        """Start RCE fetching and hourly notifications; returns the unsubscribe callback."""
        unsubs = [
            self.rce.async_add_listener(self._rce_changed),
            self.rce.async_start(),
            async_track_time_change(self.hass, self._hour_changed, minute=0, second=0),
            async_track_time_interval(
                self.hass, self._money_tick, MONEY_REFRESH, name="voltems_money"
            ),
        ]
        self._check_catalog()
        if self.dynamic is not None:
            unsubs.append(
                async_track_state_change_event(
                    self.hass, [self.dynamic.entity_id], lambda _e: self._rce_changed()
                )
            )
        self.hass.async_create_background_task(self.async_refresh_money(), "voltems_money")

        @callback
        def _stop() -> None:
            for unsub in unsubs:
                unsub()

        return _stop

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Call ``listener`` when prices or the current hour change."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    @callback
    def async_add_money_listener(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Call ``listener`` when today's money is recalculated."""
        self._money_listeners.append(listener)
        return lambda: self._money_listeners.remove(listener)

    async def _money_tick(self, _now: datetime) -> None:
        await self.async_refresh_money()

    async def async_refresh_money(self) -> None:
        """Recalculate today's PLN from 5-minute statistics; never raises (D-045)."""
        if self._money is None:
            return
        now = dt_util.utcnow()
        since = datetime.combine(now.astimezone(PRICE_TZ).date(), time(), PRICE_TZ)
        try:
            flows = await async_hourly_flows(self.hass, *self._money.energy_ids, since)
        except Exception:
            # Recorder problems must never break the integration; the panel shows "—".
            _LOGGER.debug("Statistics for today's money unavailable", exc_info=True)
            return
        if self._money.day_totals is not None:
            flows = reconcile(flows, self._money.day_totals())
        prices = {row.start: row for row in self.day(since.date())}
        self.today_money = settle(flows, prices)
        for listener in list(self._money_listeners):
            listener()

    @callback
    def _rce_changed(self) -> None:
        self.revision += 1
        self._notify()

    @callback
    def _hour_changed(self, _now: datetime) -> None:
        self._check_catalog()
        self._notify()

    @callback
    def _check_catalog(self) -> None:
        """Flag a catalog past its validity in Repairs (its rates stay in use)."""
        catalog = self.catalog
        today = dt_util.utcnow().astimezone(PRICE_TZ).date()
        if catalog is None or not catalog.outdated(today) or catalog.valid_until is None:
            ir.async_delete_issue(self.hass, DOMAIN, ISSUE_CATALOG_OUTDATED)
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            ISSUE_CATALOG_OUTDATED,
            is_fixable=False,
            is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_CATALOG_OUTDATED,
            translation_placeholders={
                "version": catalog.version,
                "valid_until": catalog.valid_until.isoformat(),
            },
        )

    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    def _context(self) -> PricingContext:
        dynamic = None
        if self.dynamic is not None:
            state = self.hass.states.get(self.dynamic.entity_id)
            fresh = hourly_prices(state.attributes) if state is not None else {}
            # The source's newest prices win; hours it dropped stay for DYNAMIC_KEEP.
            cutoff = dt_util.utcnow() - DYNAMIC_KEEP
            seen = {h: p for h, p in self._dynamic_seen.items() if h >= cutoff}
            seen.update(fresh)
            self._dynamic_seen = seen
            dynamic = dict(seen)
        return PricingContext(
            tz=PRICE_TZ,  # tariff zones run on Polish time
            catalog=self.catalog,
            tariff=self.tariff,
            sell=self.sell,
            dynamic=dynamic,
            dynamic_role=self.dynamic.role if self.dynamic is not None else "all_in",
        )

    def day(self, day: date) -> list[PriceHour]:
        """All hours of a local day (23/24/25); unknown sides are None."""
        return price_hours(self._context(), self.rce.hours(day))

    def price_rce(self, rce_hours: Sequence[RceHour]) -> list[PriceHour]:
        """Price hours of any day with RCE fetched elsewhere (statistics backfill, E7)."""
        return price_hours(self._context(), rce_hours)

    def at(self, moment: datetime) -> PriceHour | None:
        """Row of the hour containing ``moment``."""
        local = moment.astimezone(PRICE_TZ)
        start = local.replace(minute=0, second=0, microsecond=0)
        for row in self.day(local.date()):
            if row.start <= start < row.start + timedelta(hours=1):
                return row
        return None

    def now(self) -> PriceHour | None:
        """Row of the current hour."""
        return self.at(dt_util.utcnow())

    def tariff_info(self) -> TariffInfo | None:
        """Names and flags of the active tariff."""
        return tariff_info(self.tariff, self.selection, self.dynamic)
