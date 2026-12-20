"""Runtime price service: catalog + RCE cache + options -> rows, hourly notifications."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
import json
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
import pytest
from pytest_homeassistant.common import async_fire_time_changed

from custom_components.voltems.const import (
    DOMAIN,
    ISSUE_CATALOG_OUTDATED,
    OPT_DYNAMIC,
    OPT_SELL,
    OPT_TARIFF,
)
from custom_components.voltems.data import rce_source
from custom_components.voltems.data.price_service import PriceService, async_get_catalog
from custom_components.voltems.data.rce import parse_records
from custom_components.voltems.data.rce_source import RceSource

TODAY = date(2026, 11, 5)
WARSAW = ZoneInfo("Europe/Warsaw")
MORNING = datetime(2026, 11, 5, 9, 30, tzinfo=UTC)  # 10:30 local, weekday peak
FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "rce" / "2026-11-05.json"
OPTIONS: dict[str, Any] = {
    OPT_TARIFF: {
        "osd": "enea",
        "tariff": "G12w",
        "seller": "enea",
        "product": "enea_g12w_2026",
        "meter_clock": "local",
    },
    OPT_SELL: {"multiplier": 1.23, "negative_as_zero": True},
}


@pytest.fixture
async def rce(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch: pytest.MonkeyPatch
) -> RceSource:
    await hass.config.async_set_time_zone("Europe/Warsaw")
    freezer.move_to(MORNING)
    quarters = parse_records(json.loads(FIXTURE.read_text())["value"])

    async def _fetch(_session: object, day: date) -> dict[datetime, float]:
        return quarters if day == TODAY else {}

    monkeypatch.setattr(rce_source, "async_fetch_day", _fetch)
    source = RceSource(hass)
    await source.async_load()
    await source.async_tick()
    return source


async def test_rows_and_current_hour(hass: HomeAssistant, rce: RceSource) -> None:
    service = PriceService(hass, rce, await async_get_catalog(hass), OPTIONS)
    assert service.configured

    rows = service.day(TODAY)
    assert len(rows) == 24
    assert all(r.complete for r in rows)

    now = service.now()
    assert now is not None
    assert now.start == datetime(2026, 11, 5, 9, 0, tzinfo=UTC)
    assert now.zone == "peak"
    assert now.buy_final_pln_kwh is not None
    assert round(now.buy_final_pln_kwh, 4) == 1.1937

    info = service.tariff_info()
    assert info is not None
    assert info.to_dict()["product"] == "Mój weekend"
    assert info.verified


async def test_without_tariff_only_sell_is_known(hass: HomeAssistant, rce: RceSource) -> None:
    service = PriceService(hass, rce, await async_get_catalog(hass), {})
    assert not service.configured
    now = service.now()
    assert now is not None
    assert now.buy_final_pln_kwh is None
    assert now.sell_final_pln_kwh is not None
    assert service.tariff_info() is None


async def test_unknown_tariff_disables_buy(hass: HomeAssistant, rce: RceSource) -> None:
    options = {OPT_TARIFF: {**OPTIONS[OPT_TARIFF], "product": "gone"}}
    service = PriceService(hass, rce, await async_get_catalog(hass), options)
    assert not service.configured


async def test_listeners_fire_on_full_hour_and_new_prices(
    hass: HomeAssistant, rce: RceSource, freezer: FrozenDateTimeFactory
) -> None:
    service = PriceService(hass, rce, await async_get_catalog(hass), OPTIONS)
    calls: list[int] = []
    unsub = service.async_start()
    service.async_add_listener(lambda: calls.append(service.revision))
    await hass.async_block_till_done()

    next_hour = datetime(2026, 11, 5, 10, 0, tzinfo=UTC)
    freezer.move_to(next_hour)
    async_fire_time_changed(hass, next_hour)
    await hass.async_block_till_done()
    assert calls  # hourly tick
    assert calls[-1] == 0  # same prices, same revision

    rce._listeners[0]()  # simulate new RCE data
    assert calls[-1] == 1
    unsub()


async def test_catalog_past_its_validity_is_flagged_and_still_prices(
    hass: HomeAssistant, rce: RceSource, freezer: FrozenDateTimeFactory
) -> None:
    # 20.12 review: without an end date, the 2026 rates went on in 2027 without a word.
    catalog = await async_get_catalog(hass)
    assert catalog is not None
    last = catalog.valid_until
    assert last is not None
    assert (last.month, last.day) == (12, 31)  # one calendar year of tariffs
    assert not catalog.outdated(last)
    assert catalog.outdated(last + timedelta(days=1))

    freezer.move_to(datetime(last.year, 12, 31, 12, 0, tzinfo=UTC))
    service = PriceService(hass, rce, catalog, OPTIONS)
    unsub = service.async_start()
    issues = ir.async_get(hass)
    assert issues.async_get_issue(DOMAIN, ISSUE_CATALOG_OUTDATED) is None

    new_year = datetime(last.year, 12, 31, 23, 0, tzinfo=UTC)  # 1 January 00:00 in Poland
    freezer.move_to(new_year)
    async_fire_time_changed(hass, new_year)
    await hass.async_block_till_done()
    issue = issues.async_get_issue(DOMAIN, ISSUE_CATALOG_OUTDATED)
    assert issue is not None
    assert issue.translation_placeholders == {
        "version": catalog.version,
        "valid_until": last.isoformat(),
    }
    unsub()


async def test_dynamic_prices_outlive_the_sources_midnight_switch(
    hass: HomeAssistant, rce: RceSource
) -> None:
    # 20.12 review: the statistics settle 23:00 at 00:15, after the source (e.g. Pstryk)
    # dropped yesterday from its lists: BUY was unknown and retried for 7 days.
    entity = "sensor.pstryk_buy_prices"

    def hours(day: date, price: float) -> list[dict[str, Any]]:
        start = datetime.combine(day, datetime.min.time(), WARSAW).astimezone(UTC)
        return [
            {"start": (start + timedelta(hours=i)).isoformat(), "price": price} for i in range(24)
        ]

    hass.states.async_set(entity, "0.5", {"raw_today": hours(TODAY, 0.5)})
    options = {
        **OPTIONS,
        OPT_DYNAMIC: {"entity_id": entity, "role": "all_in"},
    }
    service = PriceService(hass, rce, await async_get_catalog(hass), options)
    late = datetime.combine(TODAY, datetime.min.time(), WARSAW) + timedelta(hours=23)
    before = service.at(late)
    assert before is not None
    assert before.buy_final_pln_kwh == pytest.approx(0.5)

    tomorrow = TODAY + timedelta(days=1)
    hass.states.async_set(entity, "0.7", {"raw_today": hours(tomorrow, 0.7)})
    after = service.at(late)
    assert after is not None
    assert after.buy_final_pln_kwh == pytest.approx(0.5)
