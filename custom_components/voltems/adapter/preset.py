"""Preset model and loader (``presets/*.json``).

A preset is a predefinition: it fills the mapping automatically, the user may change every field.
Field names may contain ``{n}``; such entries are expanded for every ToU slot.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Any, Final

from .capabilities import Capabilities
from .fields import SELECT_VALUES, Polarity, catalog, values_key

PRESETS_DIR: Final = Path(__file__).parent / "presets"
CUSTOM_PRESET_ID: Final = "custom"


@dataclass(frozen=True, slots=True)
class FieldSource:
    """Where a field comes from in the source integration."""

    key: str
    polarity: Polarity | None = None
    # canonical value -> source select option
    values: dict[str, str] | None = None


@dataclass(frozen=True, slots=True)
class Preset:
    """A parsed, validated preset."""

    id: str
    # Source integration platform of the entities (entity registry `platform`).
    platform: str | None
    # Template of the entity unique_id, e.g. "{serial}_{key}".
    unique_id_template: str
    capabilities: Capabilities
    sources: dict[str, FieldSource] = field(default_factory=dict)

    @property
    def is_custom(self) -> bool:
        """Custom preset: nothing is filled automatically."""
        return self.id == CUSTOM_PRESET_ID


class PresetError(ValueError):
    """Invalid preset definition."""


def _expand(name: str, source: dict[str, Any], slots: int) -> list[tuple[str, dict[str, Any]]]:
    if "{n}" not in name:
        return [(name, source)]
    return [
        (name.format(n=n), {**source, "key": str(source["key"]).format(n=n)})
        for n in range(1, slots + 1)
    ]


def _parse_source(name: str, raw: dict[str, Any], *, needs_polarity: bool) -> FieldSource:
    unknown = set(raw) - {"key", "polarity", "values"}
    if unknown or "key" not in raw:
        msg = f"{name}: bad source definition {raw}"
        raise PresetError(msg)
    polarity = Polarity(raw["polarity"]) if "polarity" in raw else None
    if needs_polarity and polarity is None:
        msg = f"{name}: polarity is required"
        raise PresetError(msg)
    values: dict[str, str] | None = raw.get("values")
    return FieldSource(key=str(raw["key"]), polarity=polarity, values=values)


def parse_preset(data: dict[str, Any]) -> Preset:
    """Validate a preset dict against the field catalog."""
    try:
        caps = Capabilities.from_dict(data.get("capabilities", {}))
        source = data.get("source", {})
        preset_id = str(data["id"])
    except (KeyError, TypeError, ValueError) as err:
        raise PresetError(str(err)) from err

    fields = catalog(caps.tou_slots)
    sources: dict[str, FieldSource] = {}
    for raw_name, raw in data.get("fields", {}).items():
        for name, src in _expand(raw_name, raw, caps.tou_slots):
            definition = fields.get(name)
            if definition is None:
                msg = f"Unknown field in preset {preset_id}: {name}"
                raise PresetError(msg)
            parsed = _parse_source(name, src, needs_polarity=bool(definition.polarities))
            if parsed.polarity is not None and parsed.polarity not in definition.polarities:
                msg = f"{name}: polarity {parsed.polarity} not allowed"
                raise PresetError(msg)
            if definition.has_values:
                expected = SELECT_VALUES[values_key(name)]
                if parsed.values is None or set(parsed.values) != expected:
                    msg = f"{name}: values must map exactly {sorted(expected)}"
                    raise PresetError(msg)
            sources[name] = parsed

    return Preset(
        id=preset_id,
        platform=source.get("platform"),
        unique_id_template=str(source.get("unique_id", "{serial}_{key}")),
        capabilities=caps,
        sources=sources,
    )


def available_presets() -> list[str]:
    """Preset ids shipped with the integration (blocking I/O)."""
    return sorted(p.stem for p in PRESETS_DIR.glob("*.json"))


def load_preset(preset_id: str) -> Preset:
    """Load and validate a shipped preset (blocking I/O, run in executor)."""
    path = PRESETS_DIR / f"{preset_id}.json"
    if path.parent != PRESETS_DIR or not path.is_file():
        msg = f"Unknown preset: {preset_id}"
        raise PresetError(msg)
    return parse_preset(json.loads(path.read_text(encoding="utf-8")))
