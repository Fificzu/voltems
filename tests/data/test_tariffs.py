"""Tariff catalog, zones and the final prices, checked against a real Enea G12w invoice (09.2026).

Invoice (net PLN/kWh): energy peak 0.6568 / off-peak 0.3515 (tariff 0.6518 / 0.3465 + excise
0.0050), network 0.2702 / 0.0813, quality 0.0332, OZE 0.0073, cogeneration 0.0030, VAT 23 %.
"""

from __future__ import annotations

import copy
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from custom_components.voltems.data.prices import (
    PricingContext,
    SellSettings,
    price_hour,
    sell_price,
)
from custom_components.voltems.data.rce import RceHour
from custom_components.voltems.data.tariffs import (
    CATALOG_FILE,
    Catalog,
    CatalogError,
    ResolvedTariff,
    TariffSelection,
    buy_components,
    load_catalog,
    parse_catalog,
    resolve,
)

WARSAW = ZoneInfo("Europe/Warsaw")
REFERENCE = TariffSelection(osd="enea", tariff="G12w", seller="enea", product="enea_g12w_2026")


@pytest.fixture(scope="module")
def catalog() -> Catalog:
    return load_catalog()


@pytest.fixture(scope="module")
def g12w(catalog: Catalog) -> ResolvedTariff:
    resolved = resolve(catalog, REFERENCE)
    assert resolved is not None
    return resolved


def _ctx(catalog: Catalog, tariff: ResolvedTariff) -> PricingContext:
    return PricingContext(tz=WARSAW, catalog=catalog, tariff=tariff, sell=SellSettings())


def _local(year: int, month: int, day: int, hour: int) -> datetime:
    return datetime(year, month, day, hour, tzinfo=WARSAW)


@pytest.mark.parametrize(
    ("local", "zone"),
    [
        (_local(2026, 11, 5, 5), "offpeak"),  # Thursday before 6
        (_local(2026, 11, 5, 6), "peak"),
        (_local(2026, 11, 5, 13), "peak"),  # no 13-15 window in Enea G12w
        (_local(2026, 11, 5, 20), "peak"),
        (_local(2026, 11, 5, 21), "offpeak"),
        (_local(2026, 11, 7, 12), "offpeak"),  # Saturday
        (_local(2026, 11, 8, 12), "offpeak"),  # Sunday
        (_local(2026, 11, 11, 12), "offpeak"),  # Wednesday, Independence Day
        (_local(2026, 7, 15, 6), "peak"),  # summer: local time, not winter clock (D-042)
    ],
)
def test_enea_g12w_zones(g12w: ResolvedTariff, local: datetime, zone: str) -> None:
    assert g12w.tariff.zone_at(local) == zone


def _resolved(catalog: Catalog, selection: TariffSelection) -> ResolvedTariff:
    resolved = resolve(catalog, selection)
    assert resolved is not None
    return resolved


def _zone(catalog: Catalog, selection: TariffSelection, local: datetime) -> str:
    result = buy_components(catalog, _resolved(catalog, selection), local)
    assert result is not None
    return result[0]


ENEA_G12 = TariffSelection(osd="enea", tariff="G12", seller="enea", product="enea_g12_2026")


@pytest.mark.parametrize(
    ("local", "local_clock", "winter_clock"),
    [
        # Winter: CET == local, both clocks agree.
        (_local(2026, 1, 15, 12), "day", "day"),
        (_local(2026, 1, 15, 13), "night", "night"),
        (_local(2026, 1, 15, 15), "day", "day"),
        (_local(2026, 1, 15, 22), "night", "night"),
        (_local(2026, 1, 15, 6), "day", "day"),
        # Summer (CEST): a meter on a fixed CET clock shifts the zones by +1 h in local time.
        (_local(2026, 7, 15, 13), "night", "day"),
        (_local(2026, 7, 15, 15), "day", "night"),
        (_local(2026, 7, 15, 22), "night", "day"),
        (_local(2026, 7, 15, 6), "day", "night"),
    ],
)
def test_enea_g12_zones_by_meter_clock(
    catalog: Catalog, local: datetime, local_clock: str, winter_clock: str
) -> None:
    assert _zone(catalog, ENEA_G12, local) == local_clock
    winter = TariffSelection.from_dict({**ENEA_G12.to_dict(), "meter_clock": "winter"})
    assert _zone(catalog, winter, local) == winter_clock


def test_winter_clock_moves_day_type_at_midnight(catalog: Catalog) -> None:
    # Monday 00:30 CEST is Sunday 23:30 CET: still the free day for a winter-clock meter.
    winter = TariffSelection.from_dict({**REFERENCE.to_dict(), "meter_clock": "winter"})
    assert _zone(catalog, winter, _local(2026, 7, 13, 6)) == "offpeak"  # 05:00 CET
    assert _zone(catalog, winter, _local(2026, 7, 13, 7)) == "peak"
    assert _zone(catalog, winter, _local(2026, 7, 13, 21)) == "peak"  # 20:00 CET
    assert _zone(catalog, winter, _local(2026, 7, 13, 22)) == "offpeak"


def test_invalid_meter_clock_is_rejected() -> None:
    with pytest.raises(ValueError, match="meter_clock"):
        TariffSelection.from_dict({**REFERENCE.to_dict(), "meter_clock": "martian"})


def test_selection_without_meter_clock_defaults_to_local() -> None:
    raw = REFERENCE.to_dict()
    del raw["meter_clock"]
    assert TariffSelection.from_dict(raw).meter_clock == "local"


def test_buy_components_match_invoice(catalog: Catalog, g12w: ResolvedTariff) -> None:
    result = buy_components(catalog, g12w, _local(2026, 9, 15, 10))
    assert result is not None
    zone, components = result
    assert zone == "peak"
    assert components == [
        ("energy", 0.6518),
        ("excise", 0.005),
        ("network", 0.2702),
        ("quality", 0.0332),
        ("oze", 0.0073),
        ("cogeneration", 0.003),
    ]
    # Invoice shows energy incl. excise as one unit price.
    assert round(components[0][1] + components[1][1], 4) == 0.6568


@pytest.mark.parametrize(
    ("local", "net", "gross"),
    [
        (_local(2026, 11, 5, 10), 0.9705, 1.1937),  # weekday peak
        (_local(2026, 11, 5, 23), 0.4763, 0.5858),  # weekday off-peak
        (_local(2026, 11, 7, 10), 0.4763, 0.5858),  # Saturday
    ],
)
def test_final_buy_price_matches_invoice_to_the_grosz(
    catalog: Catalog, g12w: ResolvedTariff, local: datetime, net: float, gross: float
) -> None:
    row = price_hour(_ctx(catalog, g12w), local.astimezone(UTC), None)
    assert row.buy_net_pln_kwh == pytest.approx(net, abs=1e-9)
    assert row.buy_final_pln_kwh is not None
    assert round(row.buy_final_pln_kwh, 4) == gross
    assert row.buy_source == "catalog"
    assert not row.complete  # no RCE given


@pytest.mark.parametrize(
    ("local", "distribution"),
    [
        # Invoice 09.2026: network 0.2702 / 0.0813 + quality 0.0332 + OZE 0.0073 + CHP 0.0030.
        (_local(2026, 11, 5, 10), (0.2702 + 0.0332 + 0.0073 + 0.0030) * 1.23),
        (_local(2026, 11, 5, 23), (0.0813 + 0.0332 + 0.0073 + 0.0030) * 1.23),
    ],
)
def test_distribution_part_matches_invoice(
    catalog: Catalog, g12w: ResolvedTariff, local: datetime, distribution: float
) -> None:
    """D-131: the deposit pays the energy part only; distribution is cash."""
    row = price_hour(_ctx(catalog, g12w), local.astimezone(UTC), None)
    assert row.buy_distribution_pln_kwh == pytest.approx(distribution, abs=1e-4)


def test_rate_changes_during_the_year(catalog: Catalog, g12w: ResolvedTariff) -> None:
    january = buy_components(catalog, g12w, _local(2026, 1, 15, 10))
    february = buy_components(catalog, g12w, _local(2026, 2, 1, 10))
    assert january is not None
    assert february is not None
    assert dict(january[1])["quality"] == 0.0331
    assert dict(february[1])["quality"] == 0.0332


def test_before_catalog_validity_there_is_no_price(catalog: Catalog, g12w: ResolvedTariff) -> None:
    assert buy_components(catalog, g12w, _local(2025, 12, 31, 10)) is None


@pytest.mark.parametrize(
    "selection",
    [
        TariffSelection(osd="pge", tariff="G12w", seller="enea", product="enea_g12w_2026"),
        TariffSelection(osd="enea", tariff="G12", seller="enea", product="enea_g12w_2026"),
        TariffSelection(osd="enea", tariff="G12w", seller="nobody", product="enea_g12w_2026"),
        TariffSelection(osd="enea", tariff="G13", seller="enea", product="enea_g12w_2026"),
    ],
)
def test_inconsistent_selection_is_rejected(catalog: Catalog, selection: TariffSelection) -> None:
    assert resolve(catalog, selection) is None


def test_selection_round_trip() -> None:
    assert TariffSelection.from_dict(REFERENCE.to_dict()) == REFERENCE


# ── SELL ────────────────────────────────────────────────────────────────


def test_sell_is_rce_times_coefficient() -> None:
    assert sell_price(1.0, SellSettings()) == pytest.approx(1.23)


def test_negative_rce_is_zero_by_default() -> None:
    assert sell_price(-0.05, SellSettings()) == 0.0
    assert sell_price(-0.05, SellSettings(negative_as_zero=False)) == pytest.approx(-0.0615)


def test_complete_row(catalog: Catalog, g12w: ResolvedTariff) -> None:
    start = _local(2026, 11, 5, 10).astimezone(UTC)
    rce = RceHour(start=start, pln_mwh=989.7, quarters=4)
    row = price_hour(_ctx(catalog, g12w), start, rce)
    assert row.complete
    assert row.rce_pln_kwh == pytest.approx(0.9897)
    assert row.sell_final_pln_kwh == pytest.approx(0.9897 * 1.23)
    data = row.to_dict()
    assert data["zone"] == "peak"
    assert data["complete"] is True
    assert [c["id"] for c in data["buy_components"]][:2] == ["energy", "excise"]


def test_incomplete_rce_hour_has_no_sell_price(catalog: Catalog, g12w: ResolvedTariff) -> None:
    start = datetime(2026, 11, 5, 9, tzinfo=UTC)
    rce = RceHour(start=start, pln_mwh=None, quarters=3)
    row = price_hour(_ctx(catalog, g12w), start, rce)
    assert row.sell_final_pln_kwh is None
    assert row.sell_source is None
    assert not row.complete


def test_sell_settings_defaults() -> None:
    assert SellSettings.from_dict(None) == SellSettings(multiplier=1.23, negative_as_zero=True)


# ── catalog validation ──────────────────────────────────────────────────


def _raw() -> dict[str, Any]:
    import json  # noqa: PLC0415

    raw: dict[str, Any] = json.loads(CATALOG_FILE.read_text(encoding="utf-8"))
    return copy.deepcopy(raw)


def _g12w(raw: dict[str, Any]) -> dict[str, Any]:
    tariff: dict[str, Any] = next(t for t in raw["osd"][0]["tariffs"] if t["code"] == "G12w")
    return tariff


def test_built_in_catalog_is_valid(catalog: Catalog) -> None:
    assert catalog.valid_from == date(2026, 1, 1)
    assert catalog.vat_rate == 0.23


@pytest.mark.parametrize(
    "breakage",
    [
        lambda raw: raw.pop("vat_rate"),
        lambda raw: raw.update(vat_rate=-1),
        lambda raw: raw.update(vat_rate=True),
        lambda raw: _g12w(raw)["rules"].pop(),  # no catch-all rule
        lambda raw: _g12w(raw)["rules"].insert(0, {"zone": "nope"}),
        lambda raw: _g12w(raw)["rules"][1].update(hours=[[6, 6]]),
        lambda raw: _g12w(raw)["rules"][1].update(days="sometimes"),
        lambda raw: _g12w(raw)["components"][0]["rates"].pop("offpeak"),
        lambda raw: raw["sellers"][0]["products"][2].update(tariff="G99"),
        lambda raw: raw["sellers"][0].update(osd=["pge"]),
    ],
)
def test_broken_catalog_is_rejected(breakage: Any) -> None:
    raw = _raw()
    breakage(raw)
    with pytest.raises(CatalogError):
        parse_catalog(raw)


# ── other OSDs (unverified) and Enea G11/G13active ──


def _sel(osd: str, tariff: str, seller: str, product: str) -> TariffSelection:
    return TariffSelection(osd=osd, tariff=tariff, seller=seller, product=product)


def test_enea_g11_matches_the_june_2026_invoice(catalog: Catalog) -> None:
    resolved = _resolved(catalog, _sel("enea", "G11", "enea", "enea_g11_2026"))
    result = buy_components(catalog, resolved, _local(2026, 6, 15, 12))
    assert result is not None
    parts = dict(result[1])
    assert round(parts["energy"] + parts["excise"], 4) == 0.503  # invoice: 0,5030
    assert parts["network"] == 0.2456
    row = price_hour(_ctx(catalog, resolved), _local(2026, 6, 15, 12).astimezone(UTC), None)
    assert row.buy_final_pln_kwh is not None
    assert round(row.buy_final_pln_kwh, 4) == round(0.7921 * 1.23, 4)


@pytest.mark.parametrize(
    ("selection", "local", "listed_gross"),
    [
        # gross: seller energy (incl. excise) + network + common fees 0.0408+0.00898+0.00369
        (_sel("pge", "G11", "pge_obrot", "pge_g11_2026"), (2026, 11, 5, 12), 0.6189 + 0.4267),
        (
            _sel("tauron", "G12", "tauron_sprzedaz", "tauron_g12_2026"),
            (2026, 11, 5, 23),
            0.5141 + 0.0686,
        ),
        (
            _sel("energa", "G12r", "energa_obrot", "energa_g12r_2026"),
            (2026, 11, 5, 15),
            0.3772 + 0.1081,
        ),
        (_sel("stoen", "G12w", "eon_polska", "eon_g12w_2026"), (2026, 11, 7, 12), 0.5467 + 0.1327),
    ],
)
def test_converted_rates_reproduce_listed_gross_prices(
    catalog: Catalog,
    selection: TariffSelection,
    local: tuple[int, int, int, int],
    listed_gross: float,
) -> None:
    resolved = _resolved(catalog, selection)
    row = price_hour(_ctx(catalog, resolved), _local(*local).astimezone(UTC), None)
    assert row.buy_final_pln_kwh is not None
    assert row.buy_final_pln_kwh == pytest.approx(
        listed_gross + 0.0408 + 0.00898 + 0.00369, abs=3e-4
    )


@pytest.mark.parametrize(
    ("selection", "local", "zone"),
    [
        # PGE G12: summer off-peak 15-17, winter 13-15
        (_sel("pge", "G12", "pge_obrot", "pge_g12_2026"), (2026, 7, 15, 16), "offpeak"),
        (_sel("pge", "G12", "pge_obrot", "pge_g12_2026"), (2026, 7, 15, 13), "peak"),
        (_sel("pge", "G12", "pge_obrot", "pge_g12_2026"), (2026, 11, 5, 13), "offpeak"),
        # PGE G12n: Sunday and holidays off-peak; Mon-Sat peak 5-1
        (_sel("pge", "G12n", "pge_obrot", "pge_g12n_2026"), (2026, 11, 7, 12), "peak"),
        (_sel("pge", "G12n", "pge_obrot", "pge_g12n_2026"), (2026, 11, 8, 12), "offpeak"),
        (_sel("pge", "G12n", "pge_obrot", "pge_g12n_2026"), (2026, 11, 11, 12), "offpeak"),
        (_sel("pge", "G12n", "pge_obrot", "pge_g12n_2026"), (2026, 11, 5, 2), "offpeak"),
        # Tauron G13: winter afternoon peak 16-21, weekends off-peak
        (
            _sel("tauron", "G13", "tauron_sprzedaz", "tauron_g13_2026"),
            (2026, 11, 5, 17),
            "afternoon_peak",
        ),
        (
            _sel("tauron", "G13", "tauron_sprzedaz", "tauron_g13_2026"),
            (2026, 11, 5, 8),
            "morning_peak",
        ),
        (_sel("tauron", "G13", "tauron_sprzedaz", "tauron_g13_2026"), (2026, 11, 7, 17), "offpeak"),
        # Enea G13active, November: recommended 23-6, restriction 7-9 and 14-21
        (
            _sel("enea", "G13active", "enea", "enea_g13active_2026"),
            (2026, 11, 5, 23),
            "recommended",
        ),
        (
            _sel("enea", "G13active", "enea", "enea_g13active_2026"),
            (2026, 11, 5, 15),
            "restriction",
        ),
        (
            _sel("enea", "G13active", "enea", "enea_g13active_2026"),
            (2026, 11, 5, 11),
            "normal",
        ),
        (
            _sel("enea", "G13active", "enea", "enea_g13active_2026"),
            (2026, 7, 5, 12),
            "recommended",
        ),
    ],
)
def test_zones_of_other_tariffs(
    catalog: Catalog, selection: TariffSelection, local: tuple[int, int, int, int], zone: str
) -> None:
    resolved = _resolved(catalog, selection)
    assert resolved.tariff.zone_at(_local(*local)) == zone


def test_every_product_prices_every_hour_of_a_year(catalog: Catalog) -> None:
    from custom_components.voltems.data.tariffs import product_choices  # noqa: PLC0415

    for osd in catalog.osd:
        for choice in product_choices(catalog, osd):
            resolved = _resolved(
                catalog,
                _sel(osd, choice.tariff.code, choice.seller.id, choice.product.id),
            )
            for day in range(0, 365, 7):
                local = _local(2026, 1, 1, 0) + timedelta(days=day)
                for hour in range(24):
                    assert buy_components(catalog, resolved, local.replace(hour=hour)) is not None


def test_cross_check_flags(catalog: Catalog) -> None:
    # Distribution of these differs by 0.01 zl/kWh from the external source (D-057);
    # TAURON G13 was checked against the official 2026 tariff (D-147).
    unverified = {
        (osd.id, code)
        for osd in catalog.osd.values()
        for code, tariff in osd.tariffs.items()
        if not tariff.verified
    }
    assert unverified == {("tauron", "G12"), ("stoen", "G12w")}
    g13 = catalog.sellers["enea"].products["enea_g13active_2026"]
    assert not g13.verified  # prices only known rounded to the grosz
