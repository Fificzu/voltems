"""One canonical value per field, whatever the source domain (D-158). Pure functions.

Canonical values: times ``H:MM``, choices their key (``grid``, ``zero_export_load``), bools
``True``/``False``, numbers floats. A source value is what the entity's write service takes:
an option (``select``), ``True``/``False`` (``switch``), a float (``number``) or ``HH:MM:SS``
(``time``).

Value maps (preset ``values``) translate canonical keys to source options:
- a choice or a bool on a ``select``: every canonical key -> one of the entity's options;
- a choice on a ``switch``: exactly two keys, one to ``"on"`` and one to ``"off"`` (a slot's grid
  charge: ``grid`` -> on, ``none`` -> off); any other key cannot be written (fail-closed);
- a bool on a ``switch``, numbers, times and readings: no map.

Fail-closed: an unknown state decodes to ``None`` and a value with no source form raises
``CodecError``. Nothing is guessed.
"""

from __future__ import annotations

from collections.abc import Mapping
import math
from typing import Final

from ..planner.model import format_hmm, parse_hmm
from .fields import FieldDef, ValueKind, value_keys

UNAVAILABLE_STATES: Final = frozenset({"unknown", "unavailable", ""})
SWITCH_STATES: Final = {"on": True, "off": False}

Value = str | float | bool
SourceValue = float | str | bool


class CodecError(ValueError):
    """A canonical value has no source form for this entity (never guessed)."""


def domain_of(entity_id: str) -> str:
    """HA domain of an entity id."""
    return entity_id.split(".", 1)[0]


def values_fit(definition: FieldDef, domain: str, values: Mapping[str, str] | None) -> bool:
    """Whether a value map has the right shape for ``definition`` read from ``domain``."""
    if domain not in definition.domains:
        return False
    keys = value_keys(definition)
    if keys is None or (definition.kind is ValueKind.BOOL and domain == "switch"):
        return values is None
    if values is None:
        return False
    if domain == "select":
        return set(values) == keys
    if domain == "switch":  # a choice over two switch states
        return set(values) <= keys and sorted(values.values()) == ["off", "on"]
    return False


def time_state(minute: int) -> str:
    """``HH:MM:SS`` as an HA ``time`` entity takes and shows it."""
    return f"{minute // 60:02d}:{minute % 60:02d}:00"


def decode(
    definition: FieldDef, entity_id: str, values: Mapping[str, str] | None, state: str
) -> Value | None:
    """Canonical value of a source state (``None`` = not known right now)."""
    if state in UNAVAILABLE_STATES:
        return None
    domain = domain_of(entity_id)
    kind = definition.kind
    if kind is ValueKind.TIME:
        minute = parse_hmm(state)
        return format_hmm(minute) if minute is not None else None
    if kind is ValueKind.NUMBER:
        try:
            number = float(state)
        except ValueError:
            return None
        return number if math.isfinite(number) else None
    if kind is ValueKind.BOOL and values is None:
        return SWITCH_STATES.get(state) if domain == "switch" else None
    if kind in (ValueKind.BOOL, ValueKind.CHOICE):
        key = next((k for k, option in (values or {}).items() if option == state), None)
        if key is None:
            return None
        return key == "on" if kind is ValueKind.BOOL else key
    return state


def encode(
    definition: FieldDef, entity_id: str, values: Mapping[str, str] | None, value: Value
) -> SourceValue:
    """Source value for a canonical one; raises ``CodecError`` when there is none.

    A start time on a ``select`` comes back as ``H:MM``: the writer still picks the source's
    own spelling among the options it offers at that moment.
    """
    domain = domain_of(entity_id)
    kind = definition.kind
    if kind is ValueKind.TIME:
        minute = parse_hmm(value) if isinstance(value, str) else None
        if minute is None:
            raise CodecError(f"{definition.name}: not a time: {value!r}")
        return time_state(minute) if domain == "time" else format_hmm(minute)
    if kind is ValueKind.NUMBER:
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise CodecError(f"{definition.name}: not a number: {value!r}")
        return float(value)
    if not values_fit(definition, domain, values):
        raise CodecError(f"{definition.name}: value map does not fit a {domain}")
    if kind is ValueKind.BOOL:
        if not isinstance(value, bool):
            raise CodecError(f"{definition.name}: not a bool: {value!r}")
        if values is None:  # a switch (values_fit allows no map only there)
            return value
        key = "on" if value else "off"
    elif kind is ValueKind.CHOICE and isinstance(value, str):
        key = value
    else:
        raise CodecError(f"{definition.name}: cannot be written")
    option = (values or {}).get(key)
    if option is None:
        raise CodecError(f"{definition.name}: no source value for {key!r}")
    if domain == "switch":
        return option == "on"
    return option


def source_text(value: SourceValue) -> str:
    """Return a source value as HA shows it in the entity state (readback)."""
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)
