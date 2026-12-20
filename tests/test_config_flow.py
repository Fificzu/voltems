"""Setup wizard and options flow against a registry populated like a real HA."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.helpers import issue_registry as ir
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.voltems import settings_logic
from custom_components.voltems.adapter.mapping import InverterMapping
from custom_components.voltems.const import (
    DOMAIN,
    ISSUE_NOT_CONFIGURED,
    OPT_BATTERY,
    OPT_DYNAMIC,
    OPT_INSTALLATION,
    OPT_INVERTER,
    OPT_SELL,
    OPT_SOLCAST,
    OPT_TARIFF,
)
from custom_components.voltems.data.solcast import Site, SolcastAuthError
from custom_components.voltems.setup_logic import mapping_to_form

from .conftest import populate_device

BATTERY = {"capacity_kwh": 31, "reserve_soc": 20, "price_pln": 11000, "cycles": 6000}
TARIFF = {
    "product": "enea/enea_g12w_2026",
    "meter_clock": "local",
    "sell": {"multiplier": 1.23, "negative_as_zero": True},
}


async def _through_tariff(hass: HomeAssistant, result: Any) -> Any:
    """From the options flow tariff_osd step: pick Enea and G12w."""
    assert result["step_id"] == "tariff_osd"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"osd": "enea", "buy_mode": "catalog"}
    )
    assert result["step_id"] == "tariff"
    result = await hass.config_entries.options.async_configure(result["flow_id"], TARIFF)
    await hass.async_block_till_done()
    return result


async def _menu(hass: HomeAssistant, entry: MockConfigEntry, step: str) -> Any:
    result: Any = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": step}
    )


async def _to_fields_step(hass: HomeAssistant, device_id: str) -> Any:
    result: Any = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "preset"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"preset": "sunsynk_kellerza"}
    )
    assert result["step_id"] == "device"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"device": device_id}
    )
    assert result["step_id"] == "fields"
    return result


def _suggested_form(result: Any) -> dict[str, dict[str, Any]]:
    """What the user submits when accepting all suggested values unchanged."""
    form: dict[str, dict[str, Any]] = {}
    for section_key, section_schema in result["data_schema"].schema.items():
        values: dict[str, Any] = {}
        for key in section_schema.schema.schema:
            suggested = (key.description or {}).get("suggested_value")
            if suggested is not None:
                values[str(key)] = suggested
        form[str(section_key)] = values
    return form


async def test_wizard_with_sunsynk_preset_needs_no_corrections(
    hass: HomeAssistant, sunsynk_device: str, bundle_dir: Path
) -> None:
    result: Any = await _to_fields_step(hass, sunsynk_device)
    assert "Wszystkie pola zmapowane poprawnie" in result["description_placeholders"]["summary"]

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], _suggested_form(result)
    )
    await hass.async_block_till_done()

    # The HA wizard ends with the mapping; battery and tariff come from the panel (D-080).
    assert result["type"] is FlowResultType.CREATE_ENTRY
    options = result["result"].options
    assert set(options) == {OPT_INVERTER}
    mapping = InverterMapping.from_dict(options[OPT_INVERTER])
    assert mapping.device_id == sunsynk_device
    assert mapping.serial == "1234567890"
    assert mapping.fields["grid_power"].entity_id == "sensor.deye_grid_ct_power"
    assert result["result"].data == {}
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_NOT_CONFIGURED) is not None


async def test_device_is_preselected(hass: HomeAssistant, sunsynk_device: str) -> None:
    result: Any = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"preset": "sunsynk_kellerza"}
    )
    key = next(iter(result["data_schema"].schema))
    assert key.default() == sunsynk_device


def _default_preset(result: Any) -> str:
    assert result["step_id"] == "preset"
    key = next(iter(result["data_schema"].schema))
    return str(key.default())


@pytest.mark.parametrize(
    ("fixture", "preset"),
    [
        ("lewa_reka_3p.json", "lewa_reka"),
        ("lewa_reka_1p.json", "lewa_reka"),
        ("ha_solarman_deye_p3.json", "ha_solarman"),
        ("ha_solarman_deye_hybrid.json", "ha_solarman"),
    ],
)
async def test_preset_of_the_found_inverter_is_preselected(
    hass: HomeAssistant, fixture: str, preset: str
) -> None:
    populate_device(hass, fixture)
    result: Any = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert _default_preset(result) == preset


async def test_sunsynk_preset_is_preselected_without_an_inverter(hass: HomeAssistant) -> None:
    result: Any = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert _default_preset(result) == "sunsynk_kellerza"


async def test_verified_preset_wins_over_an_experimental_one(
    hass: HomeAssistant, sunsynk_device: str
) -> None:
    populate_device(hass, "lewa_reka_3p.json")
    result: Any = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert _default_preset(result) == "sunsynk_kellerza"


async def test_unavailable_required_field_blocks_wizard(
    hass: HomeAssistant, sunsynk_device: str
) -> None:
    result: Any = await _to_fields_step(hass, sunsynk_device)
    hass.states.async_set("sensor.deye_battery_soc", "unavailable", {"unit_of_measurement": "%"})

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], _suggested_form(result)
    )

    assert result["step_id"] == "fields"
    # Correct mapping, data just not published yet (e.g. after an HA restart): say so.
    assert result["errors"] == {"base": "read_fields_unavailable"}
    summary = result["description_placeholders"]["summary"]
    assert "SOC baterii: encja niedostępna" in summary
    assert "Odczyt: niedostępne" in summary


async def test_control_field_of_another_device_is_refused(
    hass: HomeAssistant, sunsynk_device: str
) -> None:
    # D-107, 20.12 review: the guard writes every mapped writable entity; a field corrected
    # to another device's entity would be written too.
    result: Any = await _to_fields_step(hass, sunsynk_device)
    hass.states.async_set("number.other_device_limit", "5000", {"min": 0, "max": 9000})
    form = _suggested_form(result)
    form["control"]["export_limit_power"] = "number.other_device_limit"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], form)
    assert result["step_id"] == "fields"
    assert result["errors"] == {"base": "foreign_writable"}
    assert "number.other_device_limit" in result["description_placeholders"]["summary"]


async def test_no_devices_found(hass: HomeAssistant) -> None:
    result: Any = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"preset": "sunsynk_kellerza"}
    )
    assert result["step_id"] == "device"
    assert result["errors"] == {"base": "no_devices_found"}


async def test_custom_preset_starts_empty_and_requires_read_fields(
    hass: HomeAssistant, sunsynk_device: str
) -> None:
    result: Any = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"preset": "custom"})
    assert result["step_id"] == "fields"
    assert all(not section for section in _suggested_form(result).values())

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"read": {}, "read_optional": {}, "tou": {}, "control": {}}
    )
    assert result["errors"] == {"base": "read_fields_invalid"}


async def test_custom_signed_fields_need_polarity(hass: HomeAssistant, sunsynk_device: str) -> None:
    result: Any = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"preset": "custom"})
    raw = await _to_fields_step(hass, sunsynk_device)  # second flow just to get a full form
    form = _suggested_form(raw)
    form["read"].pop("grid_power_polarity")

    result = await hass.config_entries.flow.async_configure(result["flow_id"], form)
    assert result["errors"] == {"base": "read_fields_invalid"}
    assert "Moc sieci: nie wybrano znaku" in result["description_placeholders"]["summary"]


async def test_custom_review_says_read_only_instead_of_listing_value_maps(
    hass: HomeAssistant, sunsynk_device: str
) -> None:
    result: Any = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"preset": "custom"})
    form = _suggested_form(await _to_fields_step(hass, sunsynk_device))
    form["read"].pop("grid_power_polarity")  # keeps the form on screen

    result = await hass.config_entries.flow.async_configure(result["flow_id"], form)
    summary = result["description_placeholders"]["summary"]
    assert "Moc sieci: nie wybrano znaku" in summary
    assert "nieznane wartości wyboru" not in summary
    assert "Własne mapowanie obsługuje tylko odczyt" in summary
    assert "Harmonogram ToU: niedostępne · Sterowanie: niedostępne" in summary


async def test_preset_review_has_no_read_only_note(
    hass: HomeAssistant, sunsynk_device: str
) -> None:
    result: Any = await _to_fields_step(hass, sunsynk_device)
    assert "tylko odczyt" not in result["description_placeholders"]["summary"]


async def _mapped_entry(hass: HomeAssistant, device_id: str) -> MockConfigEntry:
    result: Any = await _to_fields_step(hass, device_id)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], _suggested_form(result)
    )
    await hass.async_block_till_done()
    entry: MockConfigEntry = result["result"]
    return entry


async def test_battery_requires_price_or_wear_cost(
    hass: HomeAssistant, sunsynk_device: str, bundle_dir: Path
) -> None:
    entry = await _mapped_entry(hass, sunsynk_device)
    result = await _menu(hass, entry, "battery")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"capacity_kwh": 31, "reserve_soc": 20, "cycles": 6000}
    )
    assert result["errors"] == {"base": "wear_required"}


async def test_battery_wear_cost_from_price_or_by_hand(
    hass: HomeAssistant, sunsynk_device: str, bundle_dir: Path
) -> None:
    entry = await _mapped_entry(hass, sunsynk_device)
    result = await _menu(hass, entry, "battery")
    await hass.config_entries.options.async_configure(result["flow_id"], BATTERY)
    await hass.async_block_till_done()
    assert entry.options[OPT_BATTERY]["wear_cost_pln_kwh"] == pytest.approx(0.0591)
    result = await _menu(hass, entry, "battery")
    await hass.config_entries.options.async_configure(
        result["flow_id"], {**BATTERY, "wear_cost_pln_kwh": 0.08}
    )
    await hass.async_block_till_done()
    assert entry.options[OPT_BATTERY]["wear_cost_pln_kwh"] == 0.08


async def test_reserve_below_inverter_minimum_is_rejected_by_the_form(
    hass: HomeAssistant, sunsynk_device: str, bundle_dir: Path
) -> None:
    entry = await _mapped_entry(hass, sunsynk_device)
    result = await _menu(hass, entry, "battery")
    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(
            result["flow_id"], {**BATTERY, "reserve_soc": 10}
        )


async def test_second_entry_is_aborted(hass: HomeAssistant) -> None:
    MockConfigEntry(domain=DOMAIN, version=3, data={}).add_to_hass(hass)

    result: Any = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "single_instance_allowed"


# ── options flow ─────────────────────────────────────────────────────────────


async def _configured_entry(hass: HomeAssistant, device_id: str) -> MockConfigEntry:
    entry = await _mapped_entry(hass, device_id)
    result = await _menu(hass, entry, "battery")
    await hass.config_entries.options.async_configure(result["flow_id"], BATTERY)
    await hass.async_block_till_done()
    await _through_tariff(hass, await _menu(hass, entry, "tariff_osd"))
    assert set(entry.options) == {OPT_INVERTER, OPT_BATTERY, OPT_TARIFF, OPT_SELL}
    # Battery and tariff alone are not enough: the load connection comes from the panel (D-084).
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_NOT_CONFIGURED) is not None
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            OPT_INSTALLATION: {"normal_variant": "zero_export_load", "slot_power_w": None},
        },
    )
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_NOT_CONFIGURED) is None
    return entry


async def test_options_battery_only(
    hass: HomeAssistant, sunsynk_device: str, bundle_dir: Path
) -> None:
    entry = await _configured_entry(hass, sunsynk_device)
    before = dict(entry.options[OPT_INVERTER])

    result: Any = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "battery"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**BATTERY, "reserve_soc": 30}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[OPT_BATTERY]["reserve_soc"] == 30
    assert entry.options[OPT_INVERTER] == before


async def test_options_same_device_keeps_user_corrections(
    hass: HomeAssistant, sunsynk_device: str, bundle_dir: Path
) -> None:
    entry = await _configured_entry(hass, sunsynk_device)
    corrected = InverterMapping.from_dict(entry.options[OPT_INVERTER])
    form = mapping_to_form(corrected)
    form["read"]["grid_power"] = "sensor.deye_grid_power"  # user prefers the internal meter

    result: Any = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "preset"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"preset": "sunsynk_kellerza"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"device": sunsynk_device}
    )
    result = await hass.config_entries.options.async_configure(result["flow_id"], form)
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert OPT_BATTERY in entry.options  # changing the mapping keeps the other sections
    assert (
        entry.options[OPT_INVERTER]["fields"]["grid_power"]["entity_id"] == "sensor.deye_grid_power"
    )

    # Re-open: the correction is suggested again instead of the preset default.
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "preset"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"preset": "sunsynk_kellerza"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"device": sunsynk_device}
    )
    assert _suggested_form(result)["read"]["grid_power"] == "sensor.deye_grid_power"


async def test_options_preselect_the_current_preset_not_the_detected_one(
    hass: HomeAssistant, sunsynk_device: str, bundle_dir: Path
) -> None:
    entry = await _configured_entry(hass, sunsynk_device)
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            OPT_INVERTER: {**entry.options[OPT_INVERTER], "preset": "custom"},
        },
    )
    await hass.async_block_till_done()

    result: Any = await _menu(hass, entry, "preset")

    assert _default_preset(result) == "custom"


async def test_options_on_unconfigured_entry_runs_wizard(
    hass: HomeAssistant, sunsynk_device: str, bundle_dir: Path
) -> None:
    entry = MockConfigEntry(domain=DOMAIN, version=3, data={}, options={})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result: Any = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "preset"


async def test_options_on_mapped_entry_offers_the_sections(
    hass: HomeAssistant, sunsynk_device: str, bundle_dir: Path
) -> None:
    entry = await _mapped_entry(hass, sunsynk_device)
    result: Any = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ["preset", "battery", "tariff_osd", "solcast"]


# ── tariff ───────────────────────────────────────────────────────────────────


async def test_options_tariff_only(
    hass: HomeAssistant, sunsynk_device: str, bundle_dir: Path
) -> None:
    entry = await _configured_entry(hass, sunsynk_device)
    before = dict(entry.options[OPT_INVERTER])

    result: Any = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "tariff_osd"}
    )
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"osd": "enea"})
    # The stored choice is preselected.
    product_key = next(k for k in result["data_schema"].schema if str(k) == "product")
    assert product_key.default() == "enea/enea_g12w_2026"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            **TARIFF,
            "meter_clock": "winter",
            "sell": {"multiplier": 1.0, "negative_as_zero": False},
        },
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[OPT_TARIFF]["meter_clock"] == "winter"
    assert entry.options[OPT_SELL] == {"multiplier": 1.0, "negative_as_zero": False}
    assert entry.options[OPT_INVERTER] == before


async def test_tariff_products_are_labelled(
    hass: HomeAssistant, sunsynk_device: str, bundle_dir: Path
) -> None:
    entry = await _mapped_entry(hass, sunsynk_device)
    result: Any = await _menu(hass, entry, "tariff_osd")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"osd": "enea"})
    product_key = next(k for k in result["data_schema"].schema if str(k) == "product")
    options = result["data_schema"].schema[product_key].config["options"]
    labels = {o["value"]: o["label"] for o in options}
    assert labels["enea/enea_g12w_2026"] == 'Enea Sprzedaż · G12w "Mój weekend"'
    assert set(labels) == {
        "enea/enea_g11_2026",
        "enea/enea_g12_2026",
        "enea/enea_g12w_2026",
        "enea/enea_g13active_2026",
    }
    assert labels["enea/enea_g13active_2026"].endswith("(niezweryfikowane)")


async def test_unknown_product_is_rejected(
    hass: HomeAssistant, sunsynk_device: str, bundle_dir: Path
) -> None:
    entry = await _mapped_entry(hass, sunsynk_device)
    result = await _menu(hass, entry, "tariff_osd")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"osd": "enea"})
    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(
            result["flow_id"], {**TARIFF, "product": "pge/whatever"}
        )


# ── Solcast ──────────────────────────────────────────────────────────────────

SITE = Site(resource_id="03a2-cacd-3385-227d", name="Dom", capacity_kw=12.0)


@pytest.fixture
def solcast_api(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    keys: list[str] = []

    async def _sites(_session: object, key: str) -> list[Site]:
        keys.append(key)
        if key == "bad":
            raise SolcastAuthError("HTTP 401")
        return [SITE]

    monkeypatch.setattr(settings_logic, "async_fetch_sites", _sites)
    return keys


async def test_solcast_detects_sites_and_rejects_a_bad_key(
    hass: HomeAssistant, sunsynk_device: str, solcast_api: list[str], bundle_dir: Path
) -> None:
    entry = await _configured_entry(hass, sunsynk_device)
    result = await _menu(hass, entry, "solcast")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"api_key": "bad", "daily_budget": 4}
    )
    assert result["errors"] == {"base": "solcast_invalid_auth"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"api_key": " key-123 ", "daily_budget": 4}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert solcast_api == ["bad", "key-123"]
    assert entry.options[OPT_SOLCAST] == {
        "api_key": "key-123",
        "sites": [SITE.to_dict()],
        "daily_budget": 4,
    }


async def _options_solcast(
    hass: HomeAssistant, entry: MockConfigEntry, data: dict[str, Any]
) -> Any:
    result: Any = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "solcast"}
    )
    result = await hass.config_entries.options.async_configure(result["flow_id"], data)
    await hass.async_block_till_done()
    return result


async def test_options_empty_key_keeps_the_stored_one(
    hass: HomeAssistant, sunsynk_device: str, solcast_api: list[str], bundle_dir: Path
) -> None:
    entry = await _configured_entry(hass, sunsynk_device)
    await _options_solcast(hass, entry, {"api_key": "key-123", "daily_budget": 4})
    await _options_solcast(hass, entry, {"daily_budget": 3})
    assert entry.options[OPT_SOLCAST]["api_key"] == "key-123"
    assert entry.options[OPT_SOLCAST]["daily_budget"] == 3
    assert solcast_api == ["key-123"]  # sites detected once, not on every save


async def test_options_disable_removes_solcast(
    hass: HomeAssistant, sunsynk_device: str, solcast_api: list[str], bundle_dir: Path
) -> None:
    entry = await _configured_entry(hass, sunsynk_device)
    await _options_solcast(hass, entry, {"api_key": "key-123", "daily_budget": 4})
    await _options_solcast(hass, entry, {"daily_budget": 4, "disable": True})
    assert OPT_SOLCAST not in entry.options


def _pstryk_json(hass: HomeAssistant, entity_id: str, name: str) -> None:
    """A ha_Pstryk 2.1.4 JSON sensor: ``prices_today`` with ``{time, price}`` (D-056)."""
    start = datetime(2026, 11, 17, tzinfo=ZoneInfo("Europe/Warsaw"))
    prices = [{"time": (start + timedelta(hours=h)).isoformat(), "price": 0.6} for h in range(24)]
    hass.states.async_set(
        entity_id,
        "0.6",
        {"prices_today": prices, "unit_of_measurement": "PLN/kWh", "friendly_name": name},
    )


async def _tariff_osd(hass: HomeAssistant, entry: MockConfigEntry, buy_mode: str) -> Any:
    result: Any = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "tariff_osd"}
    )
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"osd": "enea", "buy_mode": buy_mode}
    )


async def test_options_dynamic_price_needs_a_price_sensor(
    hass: HomeAssistant, sunsynk_device: str, bundle_dir: Path
) -> None:
    entry = await _configured_entry(hass, sunsynk_device)
    hass.states.async_set("sensor.pstryk_current_buy_price", "0.6")  # no hourly list
    result = await _tariff_osd(hass, entry, "dynamic")
    assert result["step_id"] == "tariff_osd"
    assert result["errors"] == {"base": "no_dynamic_entities"}


async def test_options_dynamic_price_is_stored_and_removed(
    hass: HomeAssistant, sunsynk_device: str, bundle_dir: Path
) -> None:
    entry = await _configured_entry(hass, sunsynk_device)
    _pstryk_json(hass, "sensor.pstryk_json_sell", "Pstryk Json Sell")
    _pstryk_json(hass, "sensor.pstryk_json_buy", "Pstryk Json Buy")

    result = await _tariff_osd(hass, entry, "dynamic")
    assert result["step_id"] == "tariff_dynamic"
    schema = result["data_schema"].schema
    entity_key = next(k for k in schema if str(k) == "entity_id")
    options = schema[entity_key].config["options"]
    assert [o["value"] for o in options] == ["sensor.pstryk_json_buy", "sensor.pstryk_json_sell"]
    assert options[0]["label"] == "Pstryk Json Buy (sensor.pstryk_json_buy)"
    assert options[1]["label"].endswith("nie do zakupu")
    product_key = next(k for k in schema if str(k) == "product")
    labels = [o["label"] for o in schema[product_key].config["options"]]
    assert "G12w" in labels
    assert len(labels) == len(set(labels))  # one option per tariff, no sellers

    await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "product": "enea/enea_g12w_2026",
            "entity_id": "sensor.pstryk_json_buy",
            "role": "energy_only",
            "meter_clock": "local",
            "sell": {"multiplier": 1.23, "negative_as_zero": True},
        },
    )
    await hass.async_block_till_done()
    assert entry.options[OPT_DYNAMIC] == {
        "entity_id": "sensor.pstryk_json_buy",
        "role": "energy_only",
    }
    assert entry.options[OPT_TARIFF]["tariff"] == "G12w"

    result = await _tariff_osd(hass, entry, "catalog")
    assert result["step_id"] == "tariff"
    await hass.config_entries.options.async_configure(result["flow_id"], TARIFF)
    await hass.async_block_till_done()
    assert OPT_DYNAMIC not in entry.options
