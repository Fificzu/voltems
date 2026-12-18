"""Experimental presets: sends wait for a test write of every write domain (D-158). Pure.

A preset not yet verified on a real inverter (ha-solarman, ESPHome Lewa-Reka) maps entities
by their names in the source integration's code. Whether a ``time`` entity takes the start
time, a ``switch`` the slot's grid charge or a ``select`` the work mode is proven only by a
write the user watches. So control may be switched on, but nothing is sent (manually or by
AUTO) until a test write (D-106) of each domain the mapping writes to was confirmed by
readback and restored.

The record belongs to one mapping: a changed entity of a writable field starts it over.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import hashlib
from typing import Any

from ..adapter.codec import domain_of
from ..adapter.mapping import InverterMapping
from ..adapter.tou import writable_entities


def mapping_key(mapping: InverterMapping) -> str:
    """Identify the writable part of a mapping (preset and entity of every writable field)."""
    writable = sorted((name, entity) for entity, name in writable_entities(mapping).items())
    text = mapping.preset_id + "|" + ";".join(f"{name}={entity}" for name, entity in writable)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def required_domains(mapping: InverterMapping) -> frozenset[str]:
    """Every domain the mapping writes to."""
    return frozenset(domain_of(entity) for entity in writable_entities(mapping))


@dataclass(frozen=True, slots=True)
class Verification:
    """Write domains confirmed by a restored test write, for one mapping."""

    key: str
    domains: frozenset[str] = frozenset()

    def to_dict(self) -> dict[str, Any]:
        """Serialise for the Store."""
        return {"key": self.key, "domains": sorted(self.domains)}

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> Verification:
        """Deserialise; malformed raises."""
        domains = raw.get("domains", [])
        if not isinstance(domains, list):
            msg = "domains must be a list"
            raise TypeError(msg)
        return cls(str(raw["key"]), frozenset(str(d) for d in domains))


def record(current: Verification | None, mapping: InverterMapping, entity_id: str) -> Verification:
    """Add the domain of a restored test write (another mapping's record is dropped)."""
    key = mapping_key(mapping)
    done = current.domains if current is not None and current.key == key else frozenset()
    return Verification(key, done | {domain_of(entity_id)})


def missing(
    current: Verification | None, mapping: InverterMapping, *, experimental: bool
) -> list[str]:
    """Write domains still to be confirmed (empty: sends may run)."""
    if not experimental:
        return []
    done: Iterable[str] = ()
    if current is not None and current.key == mapping_key(mapping):
        done = current.domains
    return sorted(required_domains(mapping) - set(done))
