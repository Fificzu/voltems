"""The simulated installation: prices, forecasts and the battery "now", as ``ScheduleInputs``.

A week is lived from local midnight seven days before the real today, from ``WEEK_START_SOC``
(``replay``): AUTO plans on the forecast, the house runs on the measured PV and consumption
(``reality``). The battery "now" is where that week has it at the current minute. From there
the panel sees a live-looking installation that the real planner plans again, exactly as in
Home Assistant, and the statistics, plan history and review of the week behind it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import Any, Final
from zoneinfo import ZoneInfo

from custom_components.voltems.auto_plan import Computed, compute, prepare
from custom_components.voltems.data.forecast_model import ForecastHour
from custom_components.voltems.data.prices import (
    PriceHour,
    PricingContext,
    SellSettings,
    price_hours,
)
from custom_components.voltems.data.rce import hourly, local_day_bounds, parse_records
from custom_components.voltems.data.solcast import Estimate
from custom_components.voltems.data.tariffs import Catalog, load_catalog, resolve
from custom_components.voltems.planner.auto_settings import AutoSettings
from custom_components.voltems.planner.full_charge import FullDemand
from custom_components.voltems.planner.inputs import horizon_end
from custom_components.voltems.planner.model import DaySchedule, ToUProgram
from custom_components.voltems.planner.settings import InstallationSettings, Profiles
from custom_components.voltems.schedule_view import ScheduleInputs
from custom_components.voltems.setup_logic import BatterySettings

from . import load, pv, reality
from .config import ConfigError, Derived, SimConfig, derive
from .replay import WEEK_DAYS, WEEK_START_SOC, LivedHour, Week, World, extend

TZ: Final = ZoneInfo("Europe/Warsaw")
HOUR: Final = timedelta(hours=1)
VOLTAGE: Final = 51.2
HISTORY_DAYS: Final = 7  # past days of prices (SELL estimates before tomorrow is published)


@dataclass(slots=True)
class SimData:
    """Raw data fetched by the page."""

    rce: dict[date, list[Mapping[str, Any]]] = field(default_factory=dict)  # PSE records per day
    meteo: Mapping[str, Any] | None = None  # Open-Meteo multi-model response (timezone=GMT)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> SimData:
        """``{"rce": {"2026-12-09": [...records]}, "meteo": {...}}``; bad parts are dropped."""
        rce: dict[date, list[Mapping[str, Any]]] = {}
        for key, records in dict(raw.get("rce") or {}).items():
            try:
                day = date.fromisoformat(str(key))
            except ValueError:
                continue
            if isinstance(records, list):
                rce[day] = [r for r in records if isinstance(r, Mapping)]
        meteo = raw.get("meteo")
        return cls(rce=rce, meteo=meteo if isinstance(meteo, Mapping) else None)


@dataclass(frozen=True, slots=True)
class Applied:
    """The schedule the visitor marked as set by hand (``schedule/mark_applied``)."""

    hours: DaySchedule
    program: ToUProgram
    at: datetime


@dataclass(frozen=True, slots=True)
class Live:
    """The installation at the current minute."""

    soc: float
    hour: LivedHour | None  # the running hour of the week


class Engine:
    """One simulated installation; reconfigured from the bar, queried by the dispatcher."""

    def __init__(
        self,
        config: SimConfig,
        data: SimData,
        now: datetime,
        tz: tzinfo = TZ,
        anchor: date | None = None,
    ) -> None:
        self.catalog: Catalog = load_catalog()
        self.tz = tz
        self.auto = AutoSettings()
        self.mode = "auto"
        self.draft: DaySchedule | None = None
        self.applied: Applied | None = None
        # Who runs the inverter from when (``replay.World.timeline``): a Manual schedule sent in
        # Manual mode, or None when the visitor switches back to AUTO.
        self.timeline: list[tuple[datetime, DaySchedule | None]] = []
        self.profiles: Profiles | None = None  # saved in the panel (schedule/settings)
        self.installation: InstallationSettings | None = None
        # Battery details saved in the panel (wear, sale margin, deposit); size and reserve
        # stay in the bar's config so both show the same.
        self.battery: BatterySettings | None = None
        self.sell = SellSettings()
        self.revision = 0
        self.config = config
        self.data = data
        self.now = now.astimezone(UTC)
        # The real today: the day is played from its midnight, also when the visitor moves the
        # clock (to tomorrow too), so the battery follows one trajectory.
        self.anchor: date = anchor or self.now.astimezone(tz).date()
        self.derived: Derived = derive(config, self.catalog)
        self.battery = None
        self.sell = SellSettings()
        self._prices: dict[date, list[PriceHour]] = {}
        self._pv: dict[datetime, Estimate] = {}
        self._temps: dict[datetime, float] = {}
        self._loads: dict[datetime, float] = {}
        self._actual_pv: dict[datetime, float] = {}
        self._actual_loads: dict[datetime, float] = {}
        self._live: Live | None = None
        self._live_week: Week | None = None  # the week ``_live`` was read from
        self._generation = 0  # data and installation (not the time)
        self._week: tuple[tuple[Any, ...], Week] | None = None
        self._rebuild()

    # ── configuration ──────────────────────────────────────────────────

    def configure(
        self,
        config: SimConfig | None = None,
        data: SimData | None = None,
        now: datetime | None = None,
        anchor: date | None = None,
    ) -> None:
        """Change the installation, the data or the time.

        Without arguments everything derived is recomputed. Only a new time keeps the lived
        week (it does not depend on "now") and reads more or less of it.
        """
        changed = config is None and data is None and now is None and anchor is None
        if config is not None and config != self.config:
            self.derived = derive(config, self.catalog)  # raises ConfigError before any change
            self.config = config
            changed = True
        if data is not None:
            self.data = data
            changed = True
        if anchor is not None and anchor != self.anchor:
            self.anchor = anchor
            changed = True
        if now is not None:
            self.now = now.astimezone(UTC)
        if changed:
            self._rebuild()
        else:
            self.revision += 1
            self._live = None

    def _rebuild(self) -> None:
        self.revision += 1
        self._generation += 1
        self._prices = {}
        self._live = None
        # The week before the anchor (its first midnight is the evening before in UTC), today,
        # tomorrow and the day after (tomorrow's horizon).
        days = [self.anchor + timedelta(days=d) for d in range(-WEEK_DAYS - 1, 4)]
        hours = [h for d in days for h in _day_hours(d, self.tz)]
        meteo = self.data.meteo if self.config.weather == "live" else None
        self._temps = pv.temperatures(meteo) if meteo else {}
        if meteo:
            self._pv = pv.from_open_meteo(meteo, self.config.pv_kwp)
        else:
            self._pv = pv.clear_sky(
                hours,
                latitude=self.config.latitude,
                longitude=self.config.longitude,
                tilt=self.config.tilt,
                azimuth=self.config.azimuth,
                kwp=self.config.pv_kwp,
                weather="sunny" if self.config.weather == "live" else self.config.weather,
                temperatures_c=self._temps,
            )
        self._loads = load.loads(
            days,
            self.tz,
            annual_kwh=self.config.annual_kwh,
            profile=self.config.profile,
            addons=self.config.addons,
            temperatures=self._temps or None,
        )
        self._actual_pv = (
            reality.actual_pv_open_meteo(meteo, self.config.pv_kwp, self._pv)
            if meteo
            else reality.actual_pv_manual(self._pv)
        )
        self._actual_loads = reality.actual_loads(self._loads, self.tz)

    @property
    def today(self) -> date:
        """Local date of ``now``."""
        return self.now.astimezone(self.tz).date()

    # ── data the integration would have ────────────────────────────────

    def price_day(self, day: date) -> list[PriceHour]:
        """Priced hours of a local day (SELL unknown where PSE has no data)."""
        if day not in self._prices:
            tariff = resolve(self.catalog, self.derived.selection)
            ctx = PricingContext(tz=self.tz, catalog=self.catalog, tariff=tariff, sell=self.sell)
            start, end = local_day_bounds(day, self.tz)
            quarters = parse_records(self.data.rce.get(day, []))
            self._prices[day] = price_hours(ctx, hourly(quarters, start, end))
        return self._prices[day]

    def forecast_day(self, day: date) -> list[ForecastHour]:
        """PV and consumption forecast of a local day; past hours carry the measured values."""
        rows: list[ForecastHour] = []
        for start in _day_hours(day, self.tz):
            past = start + HOUR <= self.now
            rows.append(
                ForecastHour(
                    start=start,
                    pv=self._pv.get(start),
                    pv_actual=self._actual_pv.get(start) if past else None,
                    load=self._loads.get(start),
                    load_actual=self._actual_loads.get(start) if past else None,
                )
            )
        return rows

    def measured_day(self, day: date) -> list[ForecastHour]:
        """Return what really happened in a local day, as a forecast the hour model can run on."""
        rows: list[ForecastHour] = []
        for start in _day_hours(day, self.tz):
            pv_kwh = self._actual_pv.get(start)
            rows.append(
                ForecastHour(
                    start=start,
                    pv=Estimate(p50=pv_kwh, p10=pv_kwh, p90=pv_kwh) if pv_kwh is not None else None,
                    pv_actual=None,
                    load=self._actual_loads.get(start),
                    load_actual=None,
                )
            )
        return rows

    def inputs(self, *, now: datetime | None = None, soc: float | None = None) -> ScheduleInputs:
        """``ScheduleInputs`` at ``now`` (default: the simulated now, with its live SOC)."""
        derived = self.derived
        tariff = resolve(self.catalog, derived.selection)
        return ScheduleInputs(
            now=now or self.now,
            tz=self.tz,
            profiles=self.profiles or derived.profiles,
            profiles_saved=self.profiles is not None,
            installation_settings=self.installation or derived.installation,
            limits=derived.limits,
            capabilities=derived.capabilities,
            physical=None,
            battery=self.battery_settings(),
            price_day=self.price_day,
            forecast_day=self.forecast_day,
            soc=soc if soc is not None else self.live().soc,
            battery_voltage=VOLTAGE,
            zone_count=len(tariff.tariff.zones) if tariff is not None else 0,
            tou_values={},
        )

    # ── the battery now ─────────────────────────────────────────────────

    def week(self) -> Week:
        """Return the week lived up to now (continued, not replayed, when the clock moves on)."""
        timeline = tuple(sorted(self.timeline, key=lambda entry: entry[0]))
        key = (
            self._generation,
            self.auto,
            self.profiles,
            self.installation,
            self.battery,
            self.sell,
            timeline,
        )
        if self._week is None or self._week[0] != key:
            start, _end = local_day_bounds(self.anchor - timedelta(days=WEEK_DAYS), self.tz)
            self._week = (key, Week(start=start, soc=WEEK_START_SOC))
        week = self._week[1]
        extend(
            week,
            World(
                inputs=lambda moment, soc: self.inputs(now=moment, soc=soc),
                actual=lambda inputs: replace(inputs, forecast_day=self.measured_day),
                auto=self.auto,
                price_day=self.price_day,
                tz=self.tz,
                timeline=timeline,
            ),
            self.now,
        )
        return week

    def live(self) -> Live:
        """SOC and the running hour, where the lived week has them at ``now``.

        Kept per week: a Manual send or a mode switch starts a new week (``week`` key), and the
        battery must show it at once, not only when the clock next moves.
        """
        week = self.week()
        if self._live is None or self._live_week is not week:
            hour = week.running(self.now)
            soc = hour.soc_at(self.now) if hour is not None else week.soc
            self._live = Live(soc=soc, hour=hour)
            self._live_week = week
        return self._live

    def plan(self) -> Computed | tuple[str, str]:
        """Plan AUTO now, from the live SOC."""
        inputs = self.inputs()
        return compute(inputs, prepare(inputs, self.auto, storm=False, full=self.full_demand()))

    def full_demand(self) -> FullDemand | None:
        """Periodic full charge (D-168): always due by the end of tomorrow, so it shows.

        The simulated week has no months of history; waiting ten days for the first one would
        make the setting look dead.
        """
        if not self.auto.full_enabled:
            return None
        return FullDemand(due=horizon_end(self.now, self.tz), hours=self.auto.full_hours)

    def battery_settings(self) -> BatterySettings:
        """Battery of the bar, with the details saved in the panel."""
        base = self.derived.battery
        if self.battery is None:
            return base
        return replace(self.battery, capacity_kwh=base.capacity_kwh, reserve_soc=base.reserve_soc)

    def with_settings(self, auto: AutoSettings) -> None:
        """Apply new AUTO settings; the day is replayed with them."""
        self.auto = auto
        self._rebuild()


def _day_hours(day: date, tz: tzinfo) -> Sequence[datetime]:
    start, end = local_day_bounds(day, tz)
    return [start + HOUR * i for i in range(int((end - start) / HOUR))]


__all__ = ["ConfigError", "Engine", "SimConfig", "SimData"]
