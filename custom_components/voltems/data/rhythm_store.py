"""Day rhythm settings and the user's day labels (D-134), kept in a Store.

Not in the entry options: the labels change every week and a change must not reload the
integration. Labels of past days stay as training data for the rhythm model.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
import logging
from typing import Any, Final

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store

from .consumption_rhythm import Rhythm

_LOGGER = logging.getLogger(__name__)

STORE_KEY: Final = "voltems.rhythm"
STORE_VERSION: Final = 1
KEEP_DAYS: Final = 60  # the model learns from 28 days


@dataclass(frozen=True, slots=True)
class RhythmState:
    """Whether the rhythm adjusts the forecast, and the labelled days."""

    enabled: bool = False
    days: Mapping[date, Rhythm] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialize for the Store."""
        return {
            "enabled": self.enabled,
            "days": {d.isoformat(): r.value for d, r in sorted(self.days.items())},
        }

    @classmethod
    def from_dict(cls, raw: object) -> RhythmState:
        """Parse stored data; invalid entries are dropped, never raise."""
        if not isinstance(raw, Mapping):
            return cls()
        days: dict[date, Rhythm] = {}
        stored = raw.get("days")
        for key, value in stored.items() if isinstance(stored, Mapping) else []:
            try:
                days[date.fromisoformat(str(key))] = Rhythm(value)
            except ValueError:
                continue
        return cls(enabled=raw.get("enabled") is True, days=days)


def prune(days: Mapping[date, Rhythm], today: date) -> dict[date, Rhythm]:
    """Drop labels older than ``KEEP_DAYS``."""
    first = today - timedelta(days=KEEP_DAYS)
    return {d: r for d, r in days.items() if d >= first}


class RhythmStore:
    """Load, change and save the rhythm state; listeners hear every change."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._store: Store[dict[str, Any]] = Store(hass, STORE_VERSION, STORE_KEY)
        self.state = RhythmState()
        self._listeners: list[Callable[[], None]] = []

    async def async_load(self) -> None:
        """Read the Store; a damaged file means "off, no labels"."""
        try:
            raw = await self._store.async_load()
        except Exception:
            _LOGGER.warning("Day rhythm store unreadable; starting empty", exc_info=True)
            raw = None
        self.state = RhythmState.from_dict(raw)

    @property
    def enabled(self) -> bool:
        """The rhythm adjusts the consumption forecast."""
        return self.state.enabled

    @property
    def labels(self) -> Mapping[date, Rhythm]:
        """Days labelled by the user."""
        return self.state.days

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Call ``listener`` after every change."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    async def async_set_enabled(self, enabled: bool) -> None:
        """Turn the rhythm on or off; labels are kept."""
        await self._async_save(RhythmState(enabled, self.state.days))

    async def async_set_day(self, day: date, rhythm: Rhythm | None, today: date) -> None:
        """Label ``day`` (None clears it); old labels are pruned on the way."""
        days = dict(self.state.days)
        if rhythm is None:
            days.pop(day, None)
        else:
            days[day] = rhythm
        await self._async_save(RhythmState(self.state.enabled, prune(days, today)))

    async def _async_save(self, state: RhythmState) -> None:
        self.state = state
        await self._store.async_save(state.to_dict())
        for listener in list(self._listeners):
            listener()
