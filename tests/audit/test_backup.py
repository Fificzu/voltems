"""Backups, export/import, log list and diagnostics over the real websocket API."""

from __future__ import annotations

import copy
from typing import Any

from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant.typing import WebSocketGenerator

from custom_components.voltems.audit.backup import (
    ImportProblem,
    diff_sections,
    keep_secrets,
    strip_secrets,
    validate_import,
)
from custom_components.voltems.const import OPT_SOLCAST
from custom_components.voltems.diagnostics import async_get_config_entry_diagnostics

from ..conftest import async_setup_voltems

SOLCAST = {"api_key": "secret-key", "sites": [], "daily_budget": 4}


async def call(ws: Any, type_: str, **data: Any) -> dict[str, Any]:
    await ws.send_json_auto_id({"type": f"voltems/{type_}", **data})
    response: dict[str, Any] = await ws.receive_json()
    return response


def test_secrets_are_stripped_and_kept() -> None:
    options = {"inverter": {}, OPT_SOLCAST: dict(SOLCAST)}
    stripped = strip_secrets(options)
    assert stripped[OPT_SOLCAST]["api_key"] is None
    assert options[OPT_SOLCAST]["api_key"] == "secret-key"  # original untouched
    assert keep_secrets(stripped, options)[OPT_SOLCAST]["api_key"] == "secret-key"
    assert OPT_SOLCAST not in keep_secrets(stripped, {})  # no key anywhere: section dropped


@pytest.mark.parametrize(
    ("payload", "code"),
    [
        ([], "not_voltems"),
        ({"kind": "other"}, "not_voltems"),
        ({"kind": "voltems-config", "schema_version": 99}, "newer_schema"),
        ({"kind": "voltems-config", "schema_version": 1, "options": {}}, "incomplete"),
        (
            {
                "kind": "voltems-config",
                "schema_version": 1,
                "options": {"inverter": {"garbage": 1}, "battery": {}},
            },
            "invalid_mapping",
        ),
    ],
)
def test_import_validation(payload: Any, code: str) -> None:
    with pytest.raises(ImportProblem) as err:
        validate_import(payload)
    assert err.value.code == code


def test_diff_sections() -> None:
    assert diff_sections({"a": 1, "b": 2}, {"b": 3, "c": 4}) == {
        "a": "removed",
        "b": "changed",
        "c": "added",
    }


async def test_settings_change_is_backed_up_and_restorable(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)
    ws = await hass_ws_client(hass)
    targets = (await call(ws, "notify/get"))["result"]["targets"]
    assert "mobile_app_pixel" not in targets
    bad = await call(ws, "notify/set", settings={"target": "mobile_app_pixel"})
    assert bad["error"]["code"] == "unknown_target"
    ok = await call(ws, "notify/set", settings={"persistent": True, "summary_hour": 7})
    assert ok["success"] is True
    assert entry.options["notify"]["summary_hour"] == 7

    backups = (await call(ws, "backup/list"))["result"]["backups"]
    assert backups[0]["reason"] == "notify"
    assert backups[0]["changes"] == {"notify": "removed"}  # the backup predates the section
    restored = await call(ws, "backup/restore", backup_id=backups[0]["id"])
    assert restored["success"] is True
    await hass.async_block_till_done()
    assert "notify" not in entry.options
    assert (await call(ws, "backup/list"))["result"]["backups"][0]["reason"] == "before_restored"
    events = (await call(ws, "audit/list", types=["config_change"]))["result"]["events"]
    assert events[0]["key"] == "config_restored"


async def test_export_and_import(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device, extra_options={OPT_SOLCAST: SOLCAST})
    ws = await hass_ws_client(hass)
    exported = (await call(ws, "config/export"))["result"]
    assert exported["kind"] == "voltems-config"
    assert exported["options"][OPT_SOLCAST]["api_key"] is None
    with_secret = (await call(ws, "config/export", include_secrets=True))["result"]
    assert with_secret["options"][OPT_SOLCAST]["api_key"] == "secret-key"

    changed = copy.deepcopy(exported)
    changed["options"]["battery"]["reserve_soc"] = 30
    preview = await call(ws, "config/import", payload=changed)
    assert preview["result"] == {"applied": False, "changes": {"battery": "changed"}}
    assert entry.options["battery"]["reserve_soc"] == 20
    applied = await call(ws, "config/import", payload=changed, confirm=True)
    assert applied["result"]["applied"] is True
    await hass.async_block_till_done()
    assert entry.options["battery"]["reserve_soc"] == 30
    assert entry.options[OPT_SOLCAST]["api_key"] == "secret-key"  # kept from the current config
    bad = await call(ws, "config/import", payload={"kind": "nope"})
    assert bad["error"]["code"] == "not_voltems"
    # D-107, 20.12 review: an imported mapping writes only the inverter's own entities.
    foreign = copy.deepcopy(exported)
    fields = foreign["options"]["inverter"]["fields"]
    fields["export_limit_power"] = {"entity_id": "number.other_device_limit"}
    refused = await call(ws, "config/import", payload=foreign, confirm=True)
    assert refused["error"]["code"] == "foreign_entities"
    assert refused["error"]["message"] == "number.other_device_limit"


async def test_diagnostics_redact_secrets(hass: HomeAssistant, sunsynk_device: str) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device, extra_options={OPT_SOLCAST: SOLCAST})
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["options"][OPT_SOLCAST]["api_key"] == "**REDACTED**"
    assert diagnostics["options"]["inverter"]["serial"] == "**REDACTED**"
    assert diagnostics["loaded"] is True
    assert "secret-key" not in repr(diagnostics)
