"""Audit log: retention, persistence, malformed entries."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import async_fire_time_changed

from custom_components.voltems.audit.log import STORAGE_KEY, AuditLog
from custom_components.voltems.audit.model import AuditEvent, EventType, Severity, prune

NOW = datetime(2026, 11, 6, 12, tzinfo=UTC)


def event(ts: datetime, kind: EventType = EventType.TOU_CHANGE) -> AuditEvent:
    return AuditEvent(ts, kind, Severity.INFO, "tou_change_external", {"fields": 1})


def test_prune_keeps_30_days() -> None:
    events = [event(NOW - timedelta(days=31)), event(NOW - timedelta(days=29))]
    assert prune(events, NOW) == events[1:]


def test_round_trip() -> None:
    original = event(NOW)
    assert AuditEvent.from_dict(original.to_dict()) == original


async def test_log_persists_and_filters(
    hass: HomeAssistant, hass_storage: dict[str, object], freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(NOW)
    hass_storage[STORAGE_KEY] = {
        "version": 1,
        "key": STORAGE_KEY,
        "data": {
            "events": [
                event(NOW - timedelta(hours=1), EventType.ERROR).to_dict(),
                {"ts": "garbage"},
                {**event(NOW).to_dict(), "ts": "2026-11-06T10:00:00"},  # naive: dropped
            ]
        },
    }
    log = AuditLog(hass)
    await log.async_load()
    seen: list[AuditEvent] = []
    log.async_add_listener(seen.append)
    log.async_add(event(NOW))
    assert [e.type for e in log.events()] == [EventType.TOU_CHANGE, EventType.ERROR]
    assert log.events([EventType.ERROR]) == [event(NOW - timedelta(hours=1), EventType.ERROR)]
    assert len(seen) == 1

    freezer.tick(timedelta(seconds=11))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    stored = hass_storage[STORAGE_KEY]
    assert isinstance(stored, dict)
    assert len(stored["data"]["events"]) == 2
