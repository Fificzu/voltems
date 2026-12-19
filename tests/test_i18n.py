"""Backend i18n helper and translation key coverage."""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant
import pytest

from custom_components.voltems.i18n import async_t, interpolate

from .conftest import INTEGRATION_DIR

PL_JSON = INTEGRATION_DIR / "translations" / "pl.json"


def _pl() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(PL_JSON.read_text(encoding="utf-8"))
    return data


async def test_t_returns_polish_text_with_params(hass: HomeAssistant) -> None:
    hass.config.language = "pl"
    text = await async_t(hass, "notify_stale_data", source="RCE")
    assert text == "Nieaktualne dane: RCE. Zapisy do falownika są wstrzymane."


async def test_t_falls_back_to_base_language(hass: HomeAssistant) -> None:
    hass.config.language = "en"
    text = await async_t(hass, "notify_stale_data", source="Solcast")
    assert text.startswith("Nieaktualne dane: Solcast.")


async def test_t_missing_key_is_visible(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    assert await async_t(hass, "does_not_exist") == "does_not_exist"
    assert "Missing translation key: does_not_exist" in caplog.text


def test_interpolate_keeps_missing_params() -> None:
    assert interpolate("{a} and {b}", {"a": 1}) == "1 and {b}"


def _python_sources() -> list[Path]:
    return sorted(INTEGRATION_DIR.rglob("*.py"))


def _used_keys() -> tuple[set[str], set[str]]:
    """Collect async_t keys (common) and exception translation_key values."""
    common: set[str] = set()
    exceptions: set[str] = set()
    for path in _python_sources():
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
            if (
                name == "async_t"
                and len(node.args) >= 2
                and isinstance(key := node.args[1], ast.Constant)
            ):
                common.add(str(key.value))
            kwargs = {kw.arg: kw.value for kw in node.keywords}
            # Exceptions pass translation_domain; selectors/issues are covered elsewhere.
            key_node = kwargs.get("translation_key")
            if "translation_domain" in kwargs and isinstance(key_node, ast.Constant):
                exceptions.add(str(key_node.value))
    return common, exceptions


def test_all_used_keys_exist_in_pl_json() -> None:
    pl = _pl()
    common, exceptions = _used_keys()

    assert exceptions, "expected at least one exception translation_key in the codebase"
    assert not common - pl.get("common", {}).keys()
    assert not exceptions - pl.get("exceptions", {}).keys()


def test_common_keys_are_flat_slugs() -> None:
    # hassfest's schema: common is {slug: str}.
    for key, value in _pl().get("common", {}).items():
        assert key == key.lower()
        assert key.replace("_", "").isalnum()
        assert isinstance(value, str)


def test_dynamic_keys_exist() -> None:
    """Keys built at runtime (statuses, selector options) are not caught by the AST scan."""
    from custom_components.voltems.adapter.fields import Polarity  # noqa: PLC0415
    from custom_components.voltems.adapter.mapping import FieldStatus  # noqa: PLC0415
    from custom_components.voltems.adapter.preset import available_presets  # noqa: PLC0415

    pl = _pl()
    for status in FieldStatus:
        assert f"field_status_{status.value}" in pl["common"]
    for key in (
        "feature_on",
        "feature_off",
        "features_summary",
        "mapping_all_ok",
        "mapping_problems",
        "mapping_custom_read_only",
    ):
        assert key in pl["common"]
    assert set(pl["selector"]["preset"]["options"]) == set(available_presets())
    assert set(pl["selector"]["polarity"]["options"]) == {p.value for p in Polarity}
    assert "not_configured" in pl["issues"]


def test_options_flow_texts_mirror_config_flow() -> None:
    pl = _pl()
    for step, texts in pl["config"]["step"].items():
        assert pl["options"]["step"][step] == texts
    assert pl["options"]["error"] == pl["config"]["error"]


def test_every_catalog_field_has_a_label() -> None:
    from custom_components.voltems.adapter.fields import catalog  # noqa: PLC0415
    from custom_components.voltems.setup_logic import SECTIONS, polarity_key  # noqa: PLC0415

    sections = _pl()["config"]["step"]["fields"]["sections"]
    for name, definition in catalog(6).items():
        labels = sections[SECTIONS[definition.group]]["data"]
        assert name in labels
        if definition.polarities:
            assert polarity_key(name) in labels


def test_fallback_translations_are_copies_of_polish() -> None:
    """v1 is Polish only; other UI languages get the same texts (D-031). Run `npm run i18n:sync`."""
    for name in ("en.json",):
        copy = PL_JSON.with_name(name)
        assert copy.read_text(encoding="utf-8") == PL_JSON.read_text(encoding="utf-8"), name
