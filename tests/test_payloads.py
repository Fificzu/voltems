"""Websocket payloads from plain data (pure, shared with the simulator, D-148)."""

from __future__ import annotations

from datetime import date
from zoneinfo import ZoneInfo

from custom_components.voltems.data.dynamic_price import DynamicSettings
from custom_components.voltems.data.forecast_model import summarize
from custom_components.voltems.data.prices import PricingContext, SellSettings, price_hours
from custom_components.voltems.data.rce import hourly, local_day_bounds
from custom_components.voltems.data.tariffs import TariffSelection, load_catalog, resolve
from custom_components.voltems.payloads import forecast_payload, prices_payload, tariff_info

WARSAW = ZoneInfo("Europe/Warsaw")
SELECTION = TariffSelection(osd="enea", tariff="G12w", seller="enea", product="enea_g12w_2026")


def test_tariff_info_needs_a_resolved_selection() -> None:
    catalog = load_catalog()
    resolved = resolve(catalog, SELECTION)
    assert tariff_info(None, SELECTION, None) is None
    assert tariff_info(resolved, None, None) is None
    info = tariff_info(resolved, SELECTION, DynamicSettings("sensor.price", "energy_only"))
    assert info is not None
    assert info.tariff == "G12w"
    assert (info.dynamic_entity, info.dynamic_role) == ("sensor.price", "energy_only")
    assert info.to_dict()["zones"] == list(info.zones)


def test_prices_payload_has_one_row_per_local_hour() -> None:
    catalog = load_catalog()
    resolved = resolve(catalog, SELECTION)
    day = date(2026, 10, 25)  # DST end: 25 hours
    start, end = local_day_bounds(day, WARSAW)
    ctx = PricingContext(tz=WARSAW, catalog=catalog, tariff=resolved, sell=SellSettings())
    payload = prices_payload(
        day,
        revision=3,
        rce_complete=False,
        vat_rate=catalog.vat_rate,
        tariff=tariff_info(resolved, SELECTION, None),
        sell=SellSettings(),
        rows=price_hours(ctx, hourly({}, start, end)),
    )
    assert payload["day"] == "2026-10-25"
    assert len(payload["rows"]) == 25
    assert payload["tariff"]["tariff"] == "G12w"
    assert all(row["sell_final_pln_kwh"] is None for row in payload["rows"])  # no RCE yet


def test_forecast_payload_without_solcast() -> None:
    payload = forecast_payload(
        date(2026, 12, 9),
        revision=0,
        solcast=None,
        consumption={"model": "v2"},
        accuracy=None,
        summary=summarize([], None, None),
        rows=[],
    )
    assert payload["solcast"] is None
    assert payload["consumption"] == {"model": "v2"}
    assert payload["summary"]["pv_complete"] is False
