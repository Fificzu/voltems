"""Shared fixtures."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import date, datetime
import json
import logging
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.voltems.adapter.mapping import EntitySnapshot, FieldMapping, RegistryEntity
from custom_components.voltems.adapter.preset import load_preset
from custom_components.voltems.const import (
    DEV_MARKER,
    DOMAIN,
    OPT_BATTERY,
    OPT_INVERTER,
    OPT_TARIFF,
    PANEL_BUNDLE,
)
from custom_components.voltems.ha_adapter import map_device

REPO_ROOT = Path(__file__).resolve().parent.parent
INTEGRATION_DIR = REPO_ROOT / "custom_components" / "voltems"


@pytest.fixture(autouse=True)
def fail_on_voltems_errors(
    request: pytest.FixtureRequest, caplog: pytest.LogCaptureFixture
) -> Iterator[None]:
    """HA logs (instead of raising) many setup failures, e.g. "Error adding entity".

    Any ERROR mentioning voltems fails the test unless it is marked
    ``@pytest.mark.allow_voltems_errors``.
    """
    yield
    if request.node.get_closest_marker("allow_voltems_errors"):
        return
    errors = [
        r.getMessage()
        for r in caplog.get_records("call")
        if r.levelno >= logging.ERROR
        and ("voltems" in r.name or "voltems" in r.getMessage() or "voltems" in (r.exc_text or ""))
    ]
    assert not errors, errors


@pytest.fixture(autouse=True)
def fail_on_voltems_deprecations(caplog: pytest.LogCaptureFixture) -> Iterator[None]:
    """HA only logs a custom integration's use of a deprecated API ("Detected that custom
    integration 'voltems' ..."), until the release that removes it. Fail the test instead,
    e.g. ``DeviceEntry.config_entries``, removed in HA 2027.10.
    """
    yield
    reports = [
        r.getMessage()
        for r in caplog.get_records("call")
        if "custom integration 'voltems'" in r.getMessage()
    ]
    assert not reports, reports


@pytest.fixture(autouse=True)
def no_rce_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Never call PSE from tests: RCE "not published yet" unless a test patches it."""

    async def _empty(_session: object, _day: date) -> dict[datetime, float]:
        return {}

    monkeypatch.setattr("custom_components.voltems.data.rce_source.async_fetch_day", _empty)


@pytest.fixture(autouse=True)
def no_solcast_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Never call Solcast from tests: an empty forecast unless a test patches it."""

    async def _empty(_session: object, _key: str, _site: str) -> dict[datetime, Any]:
        return {}

    monkeypatch.setattr(
        "custom_components.voltems.data.solcast_source.async_fetch_forecasts", _empty
    )


@pytest.fixture(autouse=True)
def bundle_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the panel at a temp frontend dir with a fake bundle.

    Autouse: tests must never depend on a locally built panel (CI has none).
    """
    (tmp_path / PANEL_BUNDLE).write_text("export {};\n")
    monkeypatch.setattr("custom_components.voltems.panel.frontend_dir", lambda: tmp_path)
    return tmp_path


@pytest.fixture
def enable_dev_marker(bundle_dir: Path) -> Callable[[], None]:
    """Return a callable that drops the dev marker into the bundle dir."""

    def _enable() -> None:
        (bundle_dir / DEV_MARKER).touch()

    return _enable


def load_sunsynk_fixture() -> dict[str, Any]:
    """Anonymised registry/state snapshot of a real Sunsynk add-on (see tests/fixtures)."""
    data: dict[str, Any] = json.loads(
        (Path(__file__).parent / "fixtures" / "sunsynk_kellerza.json").read_text("utf-8")
    )
    return data


def populate_device(hass: HomeAssistant, fixture: str) -> str:
    """Populate the registries and states from a tests/fixtures capture; return the device id."""
    raw: dict[str, Any] = json.loads(
        (REPO_ROOT / "tests" / "fixtures" / fixture).read_text(encoding="utf-8")
    )
    device_raw = raw["device"]
    entry = MockConfigEntry(
        domain=device_raw["config_entry_domain"], entry_id=device_raw["config_entry_id"]
    )
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(d, v) for d, v in device_raw["identifiers"]},
        connections={(k, v) for k, v in device_raw["connections"]},
        manufacturer=device_raw["manufacturer"],
        model=device_raw["model"],
        name=device_raw["name"],
    )
    registry = er.async_get(hass)
    for entity in raw["entities"]:
        domain, object_id = entity["entity_id"].split(".", 1)
        registry.async_get_or_create(
            domain,
            entity["platform"],
            entity["unique_id"],
            suggested_object_id=object_id,
            device_id=device.id,
            config_entry=entry,
            disabled_by=er.RegistryEntryDisabler.INTEGRATION if entity["disabled"] else None,
        )
    for entity_id, state in raw["states"].items():
        hass.states.async_set(entity_id, state["state"], state["attributes"])
    return device.id


@pytest.fixture
def sunsynk_device(hass: HomeAssistant) -> str:
    """Populate device/entity registries and states like a real HA; return the device id."""
    raw = load_sunsynk_fixture()
    mqtt_entry = MockConfigEntry(domain="mqtt")
    mqtt_entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=mqtt_entry.entry_id,
        identifiers={(d, v) for d, v in raw["device"]["identifiers"]},
        manufacturer=raw["device"]["manufacturer"],
        model=raw["device"]["model"],
        name=raw["device"]["name"],
    )
    registry = er.async_get(hass)
    for entity in raw["entities"]:
        domain, object_id = entity["entity_id"].split(".", 1)
        registry.async_get_or_create(
            domain,
            entity["platform"],
            entity["unique_id"],
            suggested_object_id=object_id,
            device_id=device.id,
            config_entry=mqtt_entry if entity["platform"] == "mqtt" else None,
        )
    for entity_id, state in raw["states"].items():
        hass.states.async_set(entity_id, state["state"], state["attributes"])
    return device.id


# ── pure adapter view of the same snapshot ──────────────────────────────────

SERIAL = "1234567890"


@dataclass
class SunsynkDevice:
    """Mutable copy of the fixture, so tests can tamper with it."""

    identifiers: list[tuple[str, str]]
    entities: list[RegistryEntity]
    states: dict[str, EntitySnapshot]

    def lookup(self, entity_id: str) -> EntitySnapshot | None:
        return self.states.get(entity_id)

    def set_state(self, entity_id: str, state: str, **attributes: Any) -> None:
        current = self.states[entity_id]
        self.states[entity_id] = EntitySnapshot(state, {**current.attributes, **attributes})


@pytest.fixture
def sunsynk() -> SunsynkDevice:
    raw = json.loads(
        (REPO_ROOT / "tests" / "fixtures" / "sunsynk_kellerza.json").read_text(encoding="utf-8")
    )
    return SunsynkDevice(
        identifiers=[(d, v) for d, v in raw["device"]["identifiers"]],
        entities=[RegistryEntity(**e) for e in raw["entities"]],
        states={k: EntitySnapshot(v["state"], v["attributes"]) for k, v in raw["states"].items()},
    )


@pytest.fixture
def lookup(sunsynk: SunsynkDevice) -> Callable[[str], EntitySnapshot | None]:
    return sunsynk.lookup


# ── configured VoltEMS entry ─────────────────────────────────────────────────

BATTERY_OPTIONS: dict[str, Any] = {
    "capacity_kwh": 30,
    "reserve_soc": 20,
    "wear_cost_pln_kwh": 0.06,
    "cycles": 6000,
}
TARIFF_OPTIONS: dict[str, Any] = {
    "osd": "enea",
    "tariff": "G12w",
    "seller": "enea",
    "product": "enea_g12w_2026",
    "meter_clock": "local",
}


async def async_setup_voltems(
    hass: HomeAssistant,
    device_id: str,
    overrides: dict[str, FieldMapping] | None = None,
    extra_options: dict[str, Any] | None = None,
) -> MockConfigEntry:
    """Set up a configured VoltEMS entry on the Sunsynk fixture device."""
    mapping = map_device(hass, load_preset("sunsynk_kellerza"), device_id)
    if overrides:
        mapping = replace(mapping, fields={**mapping.fields, **overrides})
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        data={},
        options={
            OPT_INVERTER: mapping.to_dict(),
            OPT_BATTERY: BATTERY_OPTIONS,
            OPT_TARIFF: TARIFF_OPTIONS,
            **(extra_options or {}),
        },
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


@pytest.fixture
def locked(monkeypatch: pytest.MonkeyPatch) -> None:
    """Writes locked again (the way back, D-112): the dry-run sink and the lock reasons."""
    from custom_components.voltems.executor import control, guard  # noqa: PLC0415

    monkeypatch.setattr(guard, "WRITES_UNLOCKED", False)
    monkeypatch.setattr(control, "WRITES_UNLOCKED", False)
