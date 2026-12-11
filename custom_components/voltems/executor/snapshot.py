"""Copies of the inverter settings (D-094): the 6 ToU slots and the global controls, read only.

Taken by the user before VoltEMS takes over from another controller, so its settings can
be looked up, compared or restored later. A copy is complete only when every observed field was
readable; a partial copy is kept for reference but never restored (fail-closed).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from ..adapter.tou import Value

STORAGE_KEY: Final = "voltems.inverter_snapshots"
STORAGE_VERSION: Final = 1
KEEP: Final = 10


@dataclass(frozen=True, slots=True)
class InverterSnapshot:
    """Canonical values of the observed ToU and control fields at one moment."""

    created: datetime
    label: str
    values: Mapping[str, Value | None]

    @property
    def complete(self) -> bool:
        """Every field was readable (only such a copy may be restored)."""
        return bool(self.values) and all(v is not None for v in self.values.values())

    def to_dict(self) -> dict[str, Any]:
        """Serialise for the Store and the panel."""
        return {
            "created": self.created.isoformat(),
            "label": self.label,
            "values": dict(self.values),
            "complete": self.complete,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> InverterSnapshot:
        """Deserialise; malformed raises."""
        values = raw["values"]
        if not isinstance(values, Mapping):
            msg = "snapshot values must be a mapping"
            raise TypeError(msg)
        return cls(datetime.fromisoformat(raw["created"]), str(raw.get("label", "")), dict(values))


class SnapshotStore:
    """The last ``KEEP`` copies, newest first."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self.snapshots: list[InverterSnapshot] = []

    async def async_load(self) -> None:
        """Restore the copies; malformed ones are dropped one by one."""
        raw = await self._store.async_load()
        items = raw.get("snapshots", []) if isinstance(raw, dict) else []
        snapshots: list[InverterSnapshot] = []
        for item in items:
            try:
                snapshots.append(InverterSnapshot.from_dict(item))
            except KeyError, TypeError, ValueError:
                continue
        self.snapshots = snapshots[:KEEP]

    async def async_add(self, snapshot: InverterSnapshot) -> None:
        """Keep a new copy (saved at once: it is taken right before a risky step)."""
        self.snapshots = [snapshot, *self.snapshots][:KEEP]
        await self._store.async_save({"snapshots": [s.to_dict() for s in self.snapshots]})
