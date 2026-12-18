"""Preset model and loader (``presets/*.json``).

A preset is a predefinition: it fills the mapping automatically, the user may change every field.
Field names may contain ``{n}``; such entries are expanded for every ToU slot.

Entities are found by unique_id within the chosen device (D-028). ``source.unique_id`` is a
template with ``{key}`` and the device's own ids (D-158): ``{serial}`` (device identifier of the
platform), ``{entry_id}`` (the platform's config entry, slugified as ha-solarman does) or
``{mac}`` (network MAC, upper case as ESPHome builds its ids). A field's ``key`` may be a list of
alternatives (e.g. single- and three-phase names); the first one present wins. ``domain`` names
the source domain when it is not the field's usual one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
from string import Formatter
from typing import Any, Final

from .capabilities import Capabilities
from .codec import values_fit
from .fields import Polarity, catalog

PRESETS_DIR: Final = Path(__file__).parent / "presets"
CUSTOM_PRESET_ID: Final = "custom"


@dataclass(frozen=True, slots=True)
class FieldSource:
    """Where a field comes from in the source integration."""

    key: str
    polarity: Polarity | None = None
    # canonical value -> source option ("on"/"off" for a choice on a switch)
    values: dict[str, str] | None = None
    # Source domain (``None``: the field's usual one).
    domain: str | None = None
    # Further keys tried in order when ``key`` is not on the device.
    alternatives: tuple[str, ...] = ()

    @property
    def keys(self) -> tuple[str, ...]:
        """Every key to try, in order."""
        return (self.key, *self.alternatives)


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
    # Not verified on a real inverter: sends need a test write of every write domain (D-158).
    experimental: bool = False

    @property
    def is_custom(self) -> bool:
        """Custom preset: nothing is filled automatically."""
        return self.id == CUSTOM_PRESET_ID


class PresetError(ValueError):
    """Invalid preset definition."""


TEMPLATE_KEYS: Final = frozenset({"serial", "entry_id", "mac"})


def _keys(raw: object) -> list[str]:
    keys = raw if isinstance(raw, list) else [raw]
    if not keys or not all(isinstance(k, str) and k for k in keys):
        msg = f"bad key {raw!r}"
        raise PresetError(msg)
    return [str(k) for k in keys]


def _expand(name: str, source: dict[str, Any], slots: int) -> list[tuple[str, dict[str, Any]]]:
    if "{n}" not in name:
        return [(name, source)]
    return [
        (name.format(n=n), {**source, "key": [k.format(n=n) for k in _keys(source.get("key"))]})
        for n in range(1, slots + 1)
    ]


def _parse_source(name: str, raw: dict[str, Any], *, needs_polarity: bool) -> FieldSource:
    unknown = set(raw) - {"key", "polarity", "values", "domain"}
    if unknown or "key" not in raw:
        msg = f"{name}: bad source definition {raw}"
        raise PresetError(msg)
    polarity = Polarity(raw["polarity"]) if "polarity" in raw else None
    if needs_polarity and polarity is None:
        msg = f"{name}: polarity is required"
        raise PresetError(msg)
    values: dict[str, str] | None = raw.get("values")
    domain = raw.get("domain")
    first, *rest = _keys(raw["key"])
    return FieldSource(
        key=first,
        polarity=polarity,
        values=values,
        domain=str(domain) if domain is not None else None,
        alternatives=tuple(rest),
    )


def _check_template(template: str) -> None:
    names = {name for _, name, _, _ in Formatter().parse(template) if name}
    if "key" not in names or not names - {"key"} <= TEMPLATE_KEYS:
        msg = f"bad unique_id template {template!r}"
        raise PresetError(msg)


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
            if not values_fit(definition, parsed.domain or definition.domain, parsed.values):
                msg = f"{name}: values do not fit the field on its domain"
                raise PresetError(msg)
            sources[name] = parsed

    template = str(source.get("unique_id", "{serial}_{key}"))
    _check_template(template)
    return Preset(
        id=preset_id,
        platform=source.get("platform"),
        unique_id_template=template,
        capabilities=caps,
        sources=sources,
        experimental=bool(data.get("experimental", False)),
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
