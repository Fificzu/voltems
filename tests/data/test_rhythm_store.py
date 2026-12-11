"""Day rhythm Store (D-134): parsing, pruning, saving."""

from __future__ import annotations

from datetime import date
from typing import Any

from homeassistant.core import HomeAssistant

from custom_components.voltems.data.consumption_rhythm import Rhythm
from custom_components.voltems.data.rhythm_store import (
    KEEP_DAYS,
    STORE_KEY,
    RhythmState,
    RhythmStore,
    prune,
)

TODAY = date(2026, 11, 25)


def test_state_round_trip() -> None:
    state = RhythmState(True, {TODAY: Rhythm.MORNING, date(2026, 11, 24): Rhythm.EVENING})
    raw = state.to_dict()
    assert raw == {"enabled": True, "days": {"2026-11-24": "evening", "2026-11-25": "morning"}}
    assert RhythmState.from_dict(raw) == state


def test_damaged_data_is_dropped() -> None:
    assert RhythmState.from_dict(None) == RhythmState()
    assert RhythmState.from_dict({"enabled": "yes", "days": []}) == RhythmState()
    raw: dict[str, Any] = {"enabled": True, "days": {"2026-11-25": "night", "x": "morning"}}
    assert RhythmState.from_dict(raw) == RhythmState(True, {})


def test_prune_keeps_the_learning_window() -> None:
    old = date(2026, 9, 1)
    kept = prune({old: Rhythm.MORNING, TODAY: Rhythm.EVENING}, TODAY)
    assert kept == {TODAY: Rhythm.EVENING}
    assert KEEP_DAYS >= 28


async def test_store_saves_and_notifies(hass: HomeAssistant, hass_storage: dict[str, Any]) -> None:
    store = RhythmStore(hass)
    await store.async_load()
    assert store.enabled is False
    calls: list[int] = []
    unsub = store.async_add_listener(lambda: calls.append(1))
    await store.async_set_enabled(True)
    await store.async_set_day(TODAY, Rhythm.EVENING, TODAY)
    await store.async_set_day(date(2026, 11, 24), Rhythm.MORNING, TODAY)
    await store.async_set_day(date(2026, 11, 24), None, TODAY)
    assert calls == [1, 1, 1, 1]
    unsub()
    assert hass_storage[STORE_KEY]["data"] == {
        "enabled": True,
        "days": {"2026-11-25": "evening"},
    }
    again = RhythmStore(hass)
    await again.async_load()
    assert again.enabled is True
    assert again.labels == {TODAY: Rhythm.EVENING}
