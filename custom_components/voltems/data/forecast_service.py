"""Forecast service: Solcast PV (p10/p50/p90) + consumption forecast + actuals, per hour.

The panel, the sensors and (later) the planner read the same rows. History from the recorder is
refreshed every hour shortly after the statistics are compiled; Solcast notifies on new data.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import date, datetime, timedelta, tzinfo
import logging
from typing import Any, Final

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_change
from homeassistant.util import dt as dt_util

from ..adapter.mapping import InverterMapping
from .consumption import (
    HISTORY_DAYS,
    LEVEL_DAYS,
    ConsumptionProfile,
    async_hourly_changes,
    build_profile,
    forecast,
)
from .consumption_rhythm import (
    DAY_FROM,
    DAY_TO,
    MIN_RHYTHM_DAYS,
    Rhythm,
    RhythmModel,
    fit_rhythm_model,
)
from .consumption_temp import (
    MIN_DAY_HOURS,
    TemperatureModel,
    daily_means,
    daily_totals,
    fit_temperature_model,
    temperature_days,
)
from .forecast_model import HOUR, DayRhythm, ForecastHour, ForecastSummary, accuracy, summarize
from .rce import local_day_bounds
from .rhythm_store import RhythmStore
from .solcast_source import SolcastSource
from .temperature_service import TemperatureService

_LOGGER = logging.getLogger(__name__)

ACCURACY_DAYS: Final = 7
LEARNING_DAYS: Final = 7  # below this the consumption forecast is shown as "learning"
REFRESH_MINUTE: Final = 15  # long-term statistics of the past hour are compiled by then


class ForecastService:
    """PV and consumption forecast for the panel, sensors and planner."""

    def __init__(  # noqa: PLR0913 - optional sources keyword-only
        self,
        hass: HomeAssistant,
        solcast: SolcastSource | None,
        mapping: InverterMapping,
        produced_today: Callable[[], float | None],
        *,
        temperature: TemperatureService | None = None,
        rhythm: RhythmStore | None = None,
    ) -> None:
        self.hass = hass
        self.solcast = solcast
        self._load_id = _entity(mapping, "load_energy")
        self._pv_id = _entity(mapping, "pv_energy")
        self._produced_today = produced_today
        self.temperature = temperature
        self.rhythm = rhythm
        self._rhythm_model: RhythmModel | None = None  # D-134
        self._profile = ConsumptionProfile({}, {}, None, 0)
        self._model: TemperatureModel | None = None  # v3 (D-133), None = v2
        self.temperature_days = 0
        self.consumption_accuracy: float | None = None
        self._load_actual: dict[datetime, float] = {}
        self._pv_actual: dict[datetime, float] = {}
        self._listeners: list[Callable[[], None]] = []
        self.revision = 0

    @property
    def configured(self) -> bool:
        """Solcast is set up (PV forecast available)."""
        return self.solcast is not None

    @property
    def _tz(self) -> tzinfo:
        return dt_util.get_default_time_zone()

    @callback
    def async_start(self) -> CALLBACK_TYPE:
        """Start Solcast and hourly history refreshes; returns the unsubscribe callback."""
        unsubs: list[CALLBACK_TYPE] = [
            async_track_time_change(self.hass, self._hourly, minute=REFRESH_MINUTE, second=0),
        ]
        if self.solcast is not None:
            unsubs.append(self.solcast.async_add_listener(self._changed))
            unsubs.append(self.solcast.async_start())
        if self.rhythm is not None:
            unsubs.append(self.rhythm.async_add_listener(self._rhythm_changed))
        self.hass.async_create_background_task(self.async_refresh_history(), "voltems_history")

        @callback
        def _stop() -> None:
            for unsub in unsubs:
                unsub()

        return _stop

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Call ``listener`` when the forecast changes."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    @callback
    def _changed(self) -> None:
        self.revision += 1
        for listener in list(self._listeners):
            listener()

    @callback
    def _rhythm_changed(self) -> None:
        """Refit after a label or the switch changed (labels are training data; cheap)."""
        self._fit_rhythm(dt_util.as_local(dt_util.utcnow()).date())
        self._changed()

    def _fit_rhythm(self, today: date) -> None:
        self._rhythm_model = (
            fit_rhythm_model(self._load_actual, self._tz, today, self.rhythm.labels)
            if self.rhythm is not None
            else None
        )

    async def _hourly(self, _now: datetime) -> None:
        await self.async_refresh_history()

    async def async_refresh_history(self) -> None:
        """Reload consumption history and PV actuals from the recorder; never raises."""
        now = dt_util.utcnow()
        today = dt_util.as_local(now).date()
        # The level compares the last days with their own forecast (D-115): 5 more days back.
        start, _ = local_day_bounds(today - timedelta(days=HISTORY_DAYS + LEVEL_DAYS), self._tz)
        pv_start, _ = local_day_bounds(today - timedelta(days=ACCURACY_DAYS + 1), self._tz)
        try:
            if self._load_id:
                self._load_actual = await async_hourly_changes(self.hass, self._load_id, start, now)
            if self._pv_id:
                self._pv_actual = await async_hourly_changes(self.hass, self._pv_id, pv_start, now)
        except Exception:
            # Recorder problems must never break the integration; the forecast shows "—".
            _LOGGER.debug("Statistics for the forecast unavailable", exc_info=True)
            return
        self._profile = build_profile(self._load_actual, self._tz, today)
        self._fit_rhythm(today)
        await self._refresh_temperature(now, today)
        self.consumption_accuracy = self._consumption_accuracy(today)
        self._changed()

    async def _refresh_temperature(self, now: datetime, today: date) -> None:
        """Temperature model v3 when the house heats with electricity (D-133)."""
        self._model, self.temperature_days = None, 0
        if self.temperature is None or not self.temperature.active:
            return
        await self.temperature.async_refresh(now)
        history = self.temperature.history
        self.temperature_days = temperature_days(history, self._tz, today)
        self._model = fit_temperature_model(self._load_actual, history, self._tz, today)

    @property
    def model(self) -> str:
        """Which consumption forecast runs: ``v3`` (temperature) or ``v2``."""
        return "v3" if self._model is not None else "v2"

    def _day_temperature(self, hours: list[datetime]) -> float | None:
        """Mean outdoor temperature of a day: measured hours, the rest from the forecast."""
        if self.temperature is None:
            return None
        known = {**self.temperature.forecast, **self.temperature.history}
        values = [known[h] for h in hours if h in known]
        return sum(values) / len(values) if len(values) >= MIN_DAY_HOURS else None

    def _consumption_accuracy(self, today: date) -> float | None:
        """1 - mean |day error| of the running model over the last ``ACCURACY_DAYS`` days.

        Each day is forecast as it would have been the evening before (only earlier data).
        """
        totals = daily_totals(self._load_actual, self._tz)
        means = (
            daily_means(self.temperature.history, self._tz)
            if self._model is not None and self.temperature is not None
            else {}
        )
        errors: list[float] = []
        for k in range(1, ACCURACY_DAYS + 1):
            day = today - timedelta(days=k)
            actual = totals.get(day)
            if not actual:
                continue
            start, end = local_day_bounds(day, self._tz)
            before = {t: v for t, v in self._load_actual.items() if t < start}
            hours = [start + HOUR * i for i in range(int((end - start) / HOUR))]
            if self._model is not None and self.temperature is not None and day in means:
                temps = {t: v for t, v in self.temperature.history.items() if t < start}
                model = fit_temperature_model(before, temps, self._tz, day)
                if model is not None:
                    rows = model.hours(hours, self._tz, means[day])
                    errors.append(abs(sum(v or 0 for _, v in rows) - actual) / actual)
                    continue
            profile = build_profile(before, self._tz, day)
            predicted = sum(v or 0 for _, v in forecast(profile, hours, self._tz))
            errors.append(abs(predicted - actual) / actual)
        if len(errors) < 3:
            return None
        return max(0.0, 1 - sum(errors) / len(errors))

    def rhythm_status(self) -> dict[str, Any]:
        """Day rhythm for the panel: switch, how far it learned, today's rhythm (D-134)."""
        model = self._rhythm_model
        today = dt_util.as_local(dt_util.utcnow()).date()
        return {
            "enabled": self.rhythm is not None and self.rhythm.enabled,
            "ready": model is not None,
            "morning_days": model.morning_days if model else 0,
            "evening_days": model.evening_days if model else 0,
            "needed": MIN_RHYTHM_DAYS,
            "today": rhythm.to_dict() if (rhythm := self.day_rhythm(today)) else None,
        }

    def day_rhythm(self, day: date) -> DayRhythm | None:
        """Rhythm of ``day``: the user's label, else recognized (today only); None = no change."""
        model = self._rhythm_model
        if self.rhythm is None or not self.rhythm.enabled or model is None:
            return None
        label = self.rhythm.labels.get(day)
        if label is not None:
            return DayRhythm("manual", 1.0 if label is Rhythm.MORNING else 0.0)
        if day != dt_util.as_local(dt_util.utcnow()).date():
            return None
        start, end = local_day_bounds(day, self._tz)
        hours = [start + HOUR * i for i in range(int((end - start) / HOUR))]
        base = self._day_block(hours, self._base_loads(hours))
        measured = self._day_block(hours, self._load_actual, whole_day=True)
        upto = DAY_FROM
        while upto in measured:
            upto += 1  # recognize from complete hours only
        weight = model.recognize(base, measured, upto)
        return DayRhythm("recognized", weight) if weight is not None else None

    def _day_block(
        self,
        hours: list[datetime],
        values: Mapping[datetime, float | None],
        *,
        whole_day: bool = False,
    ) -> dict[int, float]:
        """Local hour -> kWh of a day (the rhythm hours only unless ``whole_day``)."""
        out: dict[int, float] = {}
        for h in hours:
            value = values.get(h)
            local = h.astimezone(self._tz).hour
            if value is not None and (whole_day or DAY_FROM <= local < DAY_TO):
                out[local] = value
        return out

    def _base_loads(self, hours: list[datetime]) -> dict[datetime, float | None]:
        """Consumption forecast of a day without the rhythm: v3, else v2."""
        mean = self._day_temperature(hours) if self._model is not None else None
        if self._model is not None and mean is not None:
            return dict(self._model.hours(hours, self._tz, mean))
        return dict(forecast(self._profile, hours, self._tz))

    @property
    def history_days(self) -> int:
        """Days of consumption history behind the profile."""
        return self._profile.days

    @property
    def learning(self) -> bool:
        """Consumption forecast still learning (little history)."""
        return self._profile.days < LEARNING_DAYS

    def day(self, day: date) -> tuple[list[ForecastHour], ForecastSummary]:
        """Hourly rows and totals of a local day."""
        start, end = local_day_bounds(day, self._tz)
        pv = dict(self.solcast.hours(start, end)) if self.solcast is not None else {}
        hours: list[datetime] = []
        h = start
        while h < end:
            hours.append(h)
            h += HOUR
        loads = self._base_loads(hours)
        rhythm = self.day_rhythm(day)
        if rhythm is not None and self._rhythm_model is not None:
            shaped = self._rhythm_model.adjust(self._day_block(hours, loads), rhythm.morning)
            for h in hours:
                local = h.astimezone(self._tz).hour
                if DAY_FROM <= local < DAY_TO and local in shaped:
                    loads[h] = shaped[local]
        rows = [
            ForecastHour(
                start=h,
                pv=pv.get(h),
                pv_actual=self._pv_actual.get(h),
                load=loads.get(h),
                load_actual=self._load_actual.get(h),
            )
            for h in hours
        ]
        now = dt_util.utcnow()
        is_today = day == dt_util.as_local(now).date()
        produced = self._produced_today() if is_today else None
        return rows, summarize(rows, now if is_today else None, produced)

    def accuracy(self) -> float | None:
        """Historical accuracy (actual / p50) over the last full days with data."""
        if self.solcast is None:
            return None
        today = dt_util.as_local(dt_util.utcnow()).date()
        days = [
            local_day_bounds(today - timedelta(days=n), self._tz)
            for n in range(1, ACCURACY_DAYS + 1)
        ]
        first, last = days[-1][0], days[0][1]
        return accuracy(dict(self.solcast.hours(first, last)), self._pv_actual, days)


def _entity(mapping: InverterMapping, field: str) -> str | None:
    fm = mapping.fields.get(field)
    return fm.entity_id if fm else None
