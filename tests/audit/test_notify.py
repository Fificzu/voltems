"""Notifications: settings, classification, sending, throttling, stale data, daily summary."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant, ServiceCall
import pytest
from pytest_homeassistant.common import (
    async_fire_time_changed,
    async_mock_service,
)

from custom_components.voltems.audit.model import AuditEvent, EventType, Severity
from custom_components.voltems.audit.notify import (
    CATEGORIES,
    NotifySettings,
    available_targets,
    classify,
)
from custom_components.voltems.const import OPT_NOTIFY
from custom_components.voltems.stats.model import DayRecord, HourRecord

from ..conftest import async_setup_voltems

NOW = datetime(2026, 11, 6, 12, tzinfo=UTC)


def event(
    kind: EventType, key: str, severity: Severity = Severity.INFO, **params: Any
) -> AuditEvent:
    return AuditEvent(NOW, kind, severity, key, params)


def txn(key: str, txn_kind: str, **params: Any) -> AuditEvent:
    return AuditEvent(NOW, EventType.TXN, Severity.ERROR, key, {"kind": txn_kind, **params})


def test_settings_validation() -> None:
    assert NotifySettings().to_dict()["events"] == dict.fromkeys(CATEGORIES, True)
    assert not NotifySettings().enabled("errors")  # nowhere to send yet
    settings = NotifySettings.from_dict({"target": "mobile_app_pixel_9_pro", "summary_hour": 7})
    assert settings.enabled("plan_change")
    assert NotifySettings.from_dict(settings.to_dict()) == settings
    for bad in ({"target": "notify.evil; rm"}, {"summary_hour": 24}, {"events": {"spam": True}}):
        with pytest.raises(ValueError):  # noqa: PT011
            NotifySettings.from_dict(bad)


def test_classify() -> None:
    assert classify(event(EventType.PLAN, "auto_plan_adopted", reason="first")) is None
    assert classify(event(EventType.PLAN, "auto_plan_adopted", reason="better")) == "plan_change"
    assert classify(event(EventType.PLAN, "auto_plan_adopted", reason="soc_drift")) == "plan_change"
    assert classify(event(EventType.PLAN, "auto_plan_adopted", reason="grid_sale")) == "plan_change"
    # A renewal before the adopted plan runs out is routine, not a change to report (D-149).
    assert classify(event(EventType.PLAN, "auto_plan_adopted", reason="horizon")) is None
    # E4b events (D-101): automatic refusals and failed writes reach the phone, a refused send
    # from the panel does not (the panel shows its result).
    assert classify(txn("txn_rolled_back", "tou")) == "errors"
    assert classify(txn("txn_failed", "runtime")) == "errors"
    assert classify(txn("txn_rejected", "runtime")) == "errors"
    assert classify(txn("txn_rejected", "tou_repair")) == "errors"
    assert classify(txn("txn_rejected", "tou")) is None
    assert classify(txn("txn_committed", "tou")) is None
    assert classify(event(EventType.WRITE, "write_limit", limit="200")) == "write_limit"
    overdue = event(EventType.PLAN, "full_charge_overdue", Severity.WARNING, days=10)
    assert classify(overdue) == "battery_care"  # D-168
    assert classify(event(EventType.PLAN, "full_charge_done", hours=3)) is None
    assert classify(event(EventType.PLAN, "auto_plan_adopted", reason="full_charge")) == (
        "plan_change"
    )
    assert classify(event(EventType.WRITE, "inverter_write", outcome="sink_error")) is None
    assert classify(event(EventType.ERROR, "control_repair_paused")) == "errors"
    assert classify(event(EventType.CONTROL_CHANGE, "control_disabled_safe")) == "control_change"
    assert classify(event(EventType.CONTROL_CHANGE, "control_restored")) is None
    # The user's own settings change is not news to them.
    assert classify(event(EventType.PLAN, "auto_plan_adopted", reason="settings")) is None
    assert classify(event(EventType.CONTROL_CHANGE, "mode_changed")) == "control_change"
    assert (
        classify(event(EventType.DATA_ISSUE, "auto_plan_failed", Severity.WARNING)) == "stale_data"
    )
    assert classify(event(EventType.DATA_ISSUE, "inverter_data_ok")) is None
    assert classify(event(EventType.TOU_CHANGE, "tou_change_external")) is None
    assert classify(event(EventType.ERROR, "anything")) == "errors"


def test_targets_exclude_non_devices() -> None:
    services = dict.fromkeys(
        ["notify", "send_message", "persistent_notification", "mobile_app_x", "tv"]
    )
    assert available_targets(services) == ["mobile_app_x", "tv"]


async def test_plan_change_is_sent_and_throttled(
    hass: HomeAssistant, sunsynk_device: str, freezer: FrozenDateTimeFactory
) -> None:
    calls: list[ServiceCall] = async_mock_service(hass, "notify", "mobile_app_pixel")
    entry = await async_setup_voltems(
        hass, sunsynk_device, extra_options={OPT_NOTIFY: {"target": "mobile_app_pixel"}}
    )
    audit = entry.runtime_data.audit
    adopted = event(EventType.PLAN, "auto_plan_adopted", reason="better", cost=3.2)
    audit.async_add(adopted)
    await hass.async_block_till_done()
    assert len(calls) == 1
    assert calls[0].data["title"] == "VoltEMS: nowy plan AUTO"
    assert "3.2" in calls[0].data["message"]
    assert calls[0].data["data"]["clickAction"] == "/voltems/log"
    audit.async_add(adopted)
    await hass.async_block_till_done()
    assert len(calls) == 1  # throttled for an hour
    freezer.tick(timedelta(hours=1, minutes=1))
    audit.async_add(adopted)
    await hass.async_block_till_done()
    assert len(calls) == 2


async def test_disabled_category_and_persistent(hass: HomeAssistant, sunsynk_device: str) -> None:
    calls: list[ServiceCall] = async_mock_service(hass, "notify", "mobile_app_pixel")
    options = {
        "target": "mobile_app_pixel",
        "persistent": True,
        "events": {**dict.fromkeys(CATEGORIES, True), "control_change": False},
    }
    entry = await async_setup_voltems(hass, sunsynk_device, extra_options={OPT_NOTIFY: options})
    entry.runtime_data.audit.async_add(event(EventType.CONTROL_CHANGE, "mode_changed", mode="auto"))
    await hass.async_block_till_done()
    assert calls == []
    await entry.runtime_data.notifier.async_send_test()
    await hass.async_block_till_done()
    assert len(calls) == 1
    notifications = persistent_notification._async_get_or_create_notifications(hass)
    assert "voltems_test" in notifications


async def test_daily_summary_reads_yesterday_from_the_statistics(
    hass: HomeAssistant, sunsynk_device: str, freezer: FrozenDateTimeFactory
) -> None:
    # The old snapshot was overwritten after midnight and the 8:00 summary never went (D-082).
    await hass.config.async_set_time_zone("Europe/Warsaw")
    calls: list[ServiceCall] = async_mock_service(hass, "notify", "mobile_app_pixel")
    freezer.move_to("2026-11-06 07:00:10+00:00")  # 08:00 local
    entry = await async_setup_voltems(
        hass, sunsynk_device, extra_options={OPT_NOTIFY: {"target": "mobile_app_pixel"}}
    )
    notifier = entry.runtime_data.notifier
    assert await notifier.async_send_summary() is False  # nothing settled for 5.11

    hours = [HourRecord(1.0, 0.0, 0.5, 1.5, 0.0, 0.0, 0.5, 0.45)] * 23
    hours.append(HourRecord(0.0, 10.0, 0.0, 0.5, 0.0, 10.5, 0.5, 0.45))
    entry.runtime_data.stats.days[date(2026, 11, 5)] = DayRecord(hours)
    assert await notifier.async_send_summary() is True
    await hass.async_block_till_done()
    message = calls[-1].data["message"]
    assert "sprzedaż 4,50 zł (10,0 kWh)" in message
    assert "zakup 11,50 zł (23,0 kWh)" in message
    assert "bilans \u22127,00 zł" in message
    assert "PV 11,5 kWh" in message
    assert "Godziny bez danych" not in message


async def test_daily_summary_mentions_missing_hours(
    hass: HomeAssistant, sunsynk_device: str, freezer: FrozenDateTimeFactory
) -> None:
    await hass.config.async_set_time_zone("Europe/Warsaw")
    calls: list[ServiceCall] = async_mock_service(hass, "notify", "mobile_app_pixel")
    freezer.move_to("2026-11-06 07:00:10+00:00")
    entry = await async_setup_voltems(
        hass, sunsynk_device, extra_options={OPT_NOTIFY: {"target": "mobile_app_pixel"}}
    )
    hours = [HourRecord(1.0, 0.0, buy=0.5, sell=0.45)] * 20
    entry.runtime_data.stats.days[date(2026, 11, 5)] = DayRecord(hours)
    assert await entry.runtime_data.notifier.async_send_summary() is True
    await hass.async_block_till_done()
    assert "Godziny bez danych albo ceny: 4." in calls[-1].data["message"]


async def test_stale_inverter_data_waits_out_a_restart(
    hass: HomeAssistant, sunsynk_device: str, freezer: FrozenDateTimeFactory
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)
    audit = entry.runtime_data.audit
    hass.states.async_set("sensor.deye_battery_soc", "unavailable")
    for _ in range(3):  # 3 minutes: still within the grace period
        freezer.tick(timedelta(minutes=1))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert not audit.events([EventType.DATA_ISSUE])
    for _ in range(9):
        freezer.tick(timedelta(minutes=1))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    (stale,) = audit.events([EventType.DATA_ISSUE])
    assert stale.key == "inverter_data_stale"
    assert stale.severity is Severity.WARNING


async def test_e4b_events_have_readable_texts(hass: HomeAssistant, sunsynk_device: str) -> None:
    calls: list[ServiceCall] = async_mock_service(hass, "notify", "mobile_app_pixel")
    entry = await async_setup_voltems(
        hass, sunsynk_device, extra_options={OPT_NOTIFY: {"target": "mobile_app_pixel"}}
    )
    audit = entry.runtime_data.audit
    for e in (
        txn("txn_rejected", "runtime", reason="busy", written=0),
        event(EventType.ERROR, "control_repair_paused", status="committed"),
        event(EventType.CONTROL_CHANGE, "control_disabled_safe"),
        event(EventType.WRITE, "write_limit", limit="200"),
        event(
            EventType.ERROR,
            "probe_failed",
            field="prog1_capacity",
            entity_id="number.x",
            value="35",
            before="20",
            reason="sink_error",
        ),
        event(
            EventType.ERROR,
            "probe_not_restored",
            field="prog1_capacity",
            entity_id="number.x",
            value="35",
            before="20",
            reason="changed",
        ),
    ):
        audit.async_add(e)
        await hass.async_block_till_done()
    messages = [c.data["message"] for c in calls]
    assert len(messages) == 6
    assert "nie został wykonany (trwa inny zapis)" in messages[0]  # reasons in words (20.12)
    assert "wstrzymał naprawę" in messages[1]
    assert "profil bezpieczny" in messages[2]
    assert "limit zapisów" in messages[3]
    assert "Ustaw 20 ręcznie" in messages[4]
    assert "do 20 (przyczyna: wartość zmieniona w międzyczasie)" in messages[5]
    assert not any("notify_" in m for m in messages)  # every key has a text


async def test_the_same_error_is_sent_once_per_six_hours(
    hass: HomeAssistant, sunsynk_device: str, freezer: FrozenDateTimeFactory
) -> None:
    # 20.12 review: an unreadable field failed every hourly globals run, 24 messages a day.
    calls: list[ServiceCall] = async_mock_service(hass, "notify", "mobile_app_pixel")
    entry = await async_setup_voltems(
        hass, sunsynk_device, extra_options={OPT_NOTIFY: {"target": "mobile_app_pixel"}}
    )
    audit = entry.runtime_data.audit
    unreadable = "field unreadable: solar_export"
    for _ in range(3):
        audit.async_add(txn("txn_rejected", "runtime", reason=unreadable, written=0))
        await hass.async_block_till_done()
        freezer.tick(timedelta(hours=1))
    errors = [c for c in calls if c.data["data"]["tag"] == "errors"]  # the clock ages the data
    assert len(errors) == 1
    assert "pole nieczytelne (solar_export)" in errors[0].data["message"]
    audit.async_add(txn("txn_rejected", "runtime", reason="busy", written=0))  # another one
    await hass.async_block_till_done()
    assert len([c for c in calls if c.data["data"]["tag"] == "errors"]) == 2
    freezer.tick(timedelta(hours=4))
    audit.async_add(txn("txn_rejected", "runtime", reason=unreadable, written=0))
    await hass.async_block_till_done()
    assert len([c for c in calls if c.data["data"]["tag"] == "errors"]) == 3  # 6 h later
