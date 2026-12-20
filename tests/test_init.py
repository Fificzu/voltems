"""Config entry setup/unload and panel registration."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
import json
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from homeassistant.components.frontend import DATA_PANELS, EVENT_PANELS_UPDATED
from homeassistant.config_entries import ConfigEntryDisabler, ConfigEntryState
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.voltems.adapter.fields import Polarity
from custom_components.voltems.adapter.mapping import FieldMapping
from custom_components.voltems.adapter.preset import load_preset
from custom_components.voltems.const import (
    DOMAIN,
    ISSUE_NOT_CONFIGURED,
    ISSUE_TIME_ZONE,
    OPT_BATTERY,
    OPT_INVERTER,
    OPT_TARIFF,
    PANEL_BUNDLE,
    PANEL_URL_PATH,
)
from custom_components.voltems.coordinator import VoltemsRuntimeData
from custom_components.voltems.ha_adapter import map_device

from .conftest import TARIFF_OPTIONS, async_setup_voltems

BATTERY = {"capacity_kwh": 30, "reserve_soc": 20, "wear_cost_pln_kwh": 0.06, "cycles": 6000}


async def _setup(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, version=3, title="VoltEMS", data={})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _panel_config(hass: HomeAssistant) -> dict[str, Any]:
    config = hass.data[DATA_PANELS][PANEL_URL_PATH].config
    assert config is not None
    return config


def _module_url(hass: HomeAssistant) -> str:
    url: str = _panel_config(hass)["_panel_custom"]["module_url"]
    return url


async def test_setup_registers_panel(hass: HomeAssistant, bundle_dir: Path) -> None:
    entry = await _setup(hass)

    assert entry.state is ConfigEntryState.LOADED
    panel = hass.data[DATA_PANELS][PANEL_URL_PATH]
    assert panel.sidebar_title == "VoltEMS"
    assert panel.require_admin is True
    config = _panel_config(hass)
    assert config["_panel_custom"]["name"] == "voltems-panel"
    manifest = Path(__file__).parents[1] / "custom_components" / "voltems" / "manifest.json"
    assert config["version"] == json.loads(manifest.read_text())["version"]
    assert config["dev"] is False
    assert _module_url(hass).startswith(f"/voltems_static/{PANEL_BUNDLE}?v=")


def _panel_events(hass: HomeAssistant) -> list[bool]:
    """Whether the panel is registered when a frontend would read the panels after an event.

    The frontend gets ``panels_updated`` over the websocket and only then asks for the panels,
    so the answer reflects the next step of the event loop, not the moment of the event.
    """
    seen: list[bool] = []

    @callback
    def on_event(_event: Event) -> None:
        hass.loop.call_soon(lambda: seen.append(PANEL_URL_PATH in hass.data[DATA_PANELS]))

    hass.bus.async_listen(EVENT_PANELS_UPDATED, on_event)
    return seen


async def test_reload_keeps_the_open_panel(hass: HomeAssistant, bundle_dir: Path) -> None:
    # Every saved setting reloads the entry. Removing the panel even for a moment made the
    # frontend leave it for the default dashboard (found on a fresh install, 10.12).
    entry = await _setup(hass)
    events = _panel_events(hass)

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert PANEL_URL_PATH in hass.data[DATA_PANELS]
    assert events == []  # the frontend is not even told


async def test_reload_picks_up_new_bundle_without_a_gap(
    hass: HomeAssistant, bundle_dir: Path
) -> None:
    entry = await _setup(hass)
    first = _module_url(hass)
    events = _panel_events(hass)

    (bundle_dir / PANEL_BUNDLE).write_text("export const changed = 1;\n")
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert _module_url(hass) != first
    # Replaced in one step of the event loop: whenever the frontend reads the panels after
    # either event, the panel is there.
    assert events == [True, True]


async def test_disabling_removes_panel(hass: HomeAssistant, bundle_dir: Path) -> None:
    entry = await _setup(hass)

    await hass.config_entries.async_set_disabled_by(entry.entry_id, ConfigEntryDisabler.USER)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.NOT_LOADED
    assert PANEL_URL_PATH not in hass.data[DATA_PANELS]


async def test_deleting_removes_panel(hass: HomeAssistant, bundle_dir: Path) -> None:
    entry = await _setup(hass)

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()

    assert PANEL_URL_PATH not in hass.data[DATA_PANELS]


async def test_dev_marker_uses_uncached_route(
    hass: HomeAssistant, enable_dev_marker: Callable[[], None]
) -> None:
    enable_dev_marker()
    await _setup(hass)

    assert _module_url(hass).startswith(f"/voltems_static_dev/{PANEL_BUNDLE}?v=")
    assert _panel_config(hass)["dev"] is True


@pytest.mark.allow_voltems_errors
async def test_missing_bundle_fails_setup(
    hass: HomeAssistant, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setattr("custom_components.voltems.panel.frontend_dir", lambda: empty)

    entry = await _setup(hass)

    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert PANEL_URL_PATH not in hass.data.get(DATA_PANELS, {})


# ── migration and repairs ────────────────────────────────────────────────────


async def test_e0_entry_is_migrated_and_flagged_as_not_configured(
    hass: HomeAssistant, bundle_dir: Path
) -> None:
    entry = MockConfigEntry(domain=DOMAIN, version=1, title="VoltEMS", data={})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.version == 5
    assert entry.state is ConfigEntryState.LOADED
    issue = ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_NOT_CONFIGURED)
    assert issue is not None
    assert issue.translation_key == ISSUE_NOT_CONFIGURED


async def test_configured_entry_clears_the_issue(
    hass: HomeAssistant, bundle_dir: Path, sunsynk_device: str
) -> None:
    ir.async_create_issue(
        hass,
        DOMAIN,
        ISSUE_NOT_CONFIGURED,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_NOT_CONFIGURED,
    )
    mapping = map_device(hass, load_preset("sunsynk_kellerza"), sunsynk_device)
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        data={},
        options={
            OPT_INVERTER: mapping.to_dict(),
            OPT_BATTERY: BATTERY,
            OPT_TARIFF: TARIFF_OPTIONS,
        },
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_NOT_CONFIGURED) is None


async def test_battery_and_tariff_are_required_to_run(
    hass: HomeAssistant, bundle_dir: Path, sunsynk_device: str
) -> None:
    # The HA wizard only maps the inverter; the panel asks for the rest (D-080).
    mapping = map_device(hass, load_preset("sunsynk_kellerza"), sunsynk_device)
    entry = MockConfigEntry(
        domain=DOMAIN, version=4, data={}, options={OPT_INVERTER: mapping.to_dict()}
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert not isinstance(getattr(entry, "runtime_data", None), VoltemsRuntimeData)
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_NOT_CONFIGURED) is not None
    assert _panel_config(hass)  # the panel runs and shows its setup screen


@pytest.mark.allow_voltems_errors
async def test_newer_entry_version_is_refused(hass: HomeAssistant, bundle_dir: Path) -> None:
    entry = MockConfigEntry(domain=DOMAIN, version=6, data={})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.MIGRATION_ERROR


async def test_invalid_stored_mapping_is_treated_as_unconfigured(
    hass: HomeAssistant, bundle_dir: Path
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        data={},
        options={OPT_INVERTER: {"garbage": 1}, OPT_BATTERY: BATTERY},
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_NOT_CONFIGURED) is not None
    assert hass.states.get("sensor.voltems_status") is None


async def test_v2_entry_gains_new_preset_fields_and_keeps_corrections(
    hass: HomeAssistant, sunsynk_device: str
) -> None:
    mapping = map_device(hass, load_preset("sunsynk_kellerza"), sunsynk_device)
    old_fields = {k: v for k, v in mapping.fields.items() if not k.startswith("day_")}
    old_fields["grid_power"] = FieldMapping(
        "sensor.deye_grid_power", Polarity.POSITIVE_IS_IMPORT
    )  # user correction
    old = replace(mapping, fields=old_fields)
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        data={},
        options={OPT_INVERTER: old.to_dict(), OPT_BATTERY: BATTERY},
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.version == 5
    fields = entry.options[OPT_INVERTER]["fields"]
    assert fields["day_grid_import_energy"]["entity_id"] == "sensor.deye_day_grid_import"
    assert fields["grid_power"]["entity_id"] == "sensor.deye_grid_power"


async def test_v4_entry_gains_the_grid_connection(hass: HomeAssistant, sunsynk_device: str) -> None:
    # D-144: the preset gained `grid_connected`; existing installations get it on upgrade.
    mapping = map_device(hass, load_preset("sunsynk_kellerza"), sunsynk_device)
    old = replace(
        mapping, fields={k: v for k, v in mapping.fields.items() if k != "grid_connected"}
    )
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=4,
        data={},
        options={OPT_INVERTER: old.to_dict(), OPT_BATTERY: BATTERY},
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.version == 5
    fields = entry.options[OPT_INVERTER]["fields"]
    assert fields["grid_connected"]["entity_id"] == "binary_sensor.deye_grid_connected"


async def test_time_zone_other_than_poland_is_flagged_and_prices_stay_polish(
    hass: HomeAssistant, bundle_dir: Path, sunsynk_device: str
) -> None:
    # 20.12 (Filip): prices, tariff zones and statistics run on Polish time whatever HA's time
    # zone; another zone is flagged because the schedule's hours would not line up.
    assert hass.config.time_zone != "Europe/Warsaw"  # the test default
    entry = await async_setup_voltems(hass, sunsynk_device)
    issue = ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_TIME_ZONE)
    assert issue is not None
    assert issue.translation_placeholders == {"time_zone": hass.config.time_zone}
    warsaw = ZoneInfo("Europe/Warsaw")
    prices = entry.runtime_data.prices
    # G12w (Enea): a workday is peak until 21:00 Polish time.
    peak = prices.at(datetime(2026, 11, 18, 20, 30, tzinfo=warsaw))
    cheap = prices.at(datetime(2026, 11, 18, 21, 30, tzinfo=warsaw))
    assert peak is not None
    assert cheap is not None
    assert (peak.zone, cheap.zone) == ("peak", "offpeak")

    await hass.config.async_set_time_zone("Europe/Warsaw")
    assert await hass.config_entries.async_reload(entry.entry_id)
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_TIME_ZONE) is None
