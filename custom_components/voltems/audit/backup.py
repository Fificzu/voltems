"""Configuration backups, export and import (07, D-074).

A backup (the whole ``entry.options`` and the schedule Store) is taken automatically before
every configuration change; the last 20 are kept. Export is versioned JSON without secrets
unless asked; import validates, shows what would change, and is applied only after a backup.
"""

from __future__ import annotations

from collections.abc import Mapping
import copy
from dataclasses import dataclass
from datetime import datetime
import logging
from typing import Any, Final
from uuid import uuid4

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from ..adapter.mapping import InverterMapping
from ..const import OPT_BATTERY, OPT_INVERTER, OPT_SOLCAST

_LOGGER = logging.getLogger(__name__)

STORAGE_KEY: Final = "voltems.backups"
STORAGE_VERSION: Final = 1
MAX_BACKUPS: Final = 20
SCHEMA_VERSION: Final = 1
EXPORT_KIND: Final = "voltems-config"
SECRET_PATHS: Final = ((OPT_SOLCAST, "api_key"),)


class ImportProblem(ValueError):
    """The file cannot be imported; ``code`` is an i18n slug."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


@dataclass(frozen=True, slots=True)
class Backup:
    """One snapshot."""

    id: str
    created: datetime
    reason: str
    options: dict[str, Any]
    schedule: dict[str, Any] | None

    def summary(self) -> dict[str, Any]:
        """List entry for the panel (no content)."""
        return {"id": self.id, "created": self.created.isoformat(), "reason": self.reason}

    def to_dict(self) -> dict[str, Any]:
        """Serialise."""
        return {**self.summary(), "options": self.options, "schedule": self.schedule}

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> Backup:
        """Deserialise; raises on malformed data."""
        return cls(
            id=str(raw["id"]),
            created=datetime.fromisoformat(str(raw["created"])),
            reason=str(raw["reason"]),
            options=dict(raw["options"]),
            schedule=dict(raw["schedule"]) if raw.get("schedule") is not None else None,
        )


def strip_secrets(options: Mapping[str, Any]) -> dict[str, Any]:
    """Copy of the options with secrets blanked (None)."""
    result = copy.deepcopy(dict(options))
    for section, key in SECRET_PATHS:
        if isinstance(result.get(section), dict) and key in result[section]:
            result[section][key] = None
    return result


def keep_secrets(new: Mapping[str, Any], current: Mapping[str, Any]) -> dict[str, Any]:
    """Fill blank secrets of imported options from the current configuration."""
    result = copy.deepcopy(dict(new))
    for section, key in SECRET_PATHS:
        target = result.get(section)
        if isinstance(target, dict) and target.get(key) is None:
            existing = current.get(section)
            if isinstance(existing, dict) and existing.get(key):
                target[key] = existing[key]
            else:
                result.pop(section)  # a section without its secret is useless
    return result


def export_payload(
    options: Mapping[str, Any],
    schedule: Mapping[str, Any] | None,
    version: str | None,
    *,
    include_secrets: bool,
) -> dict[str, Any]:
    """Versioned export file."""
    return {
        "kind": EXPORT_KIND,
        "schema_version": SCHEMA_VERSION,
        "voltems_version": version,
        "created": dt_util.utcnow().isoformat(),
        "options": copy.deepcopy(dict(options)) if include_secrets else strip_secrets(options),
        "schedule": copy.deepcopy(dict(schedule)) if schedule is not None else None,
    }


def validate_import(payload: Any) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Options and schedule of an export file; raises ``ImportProblem``."""
    if not isinstance(payload, dict) or payload.get("kind") != EXPORT_KIND:
        raise ImportProblem("not_voltems")
    version = payload.get("schema_version")
    if not isinstance(version, int) or version > SCHEMA_VERSION:
        raise ImportProblem("newer_schema", str(version))
    options = payload.get("options")
    if not isinstance(options, dict) or OPT_INVERTER not in options or OPT_BATTERY not in options:
        raise ImportProblem("incomplete")
    try:
        InverterMapping.from_dict(options[OPT_INVERTER])
    except (KeyError, TypeError, ValueError) as err:
        raise ImportProblem("invalid_mapping", str(err)) from err
    schedule = payload.get("schedule")
    if schedule is not None and not isinstance(schedule, dict):
        raise ImportProblem("invalid_schedule")
    return options, schedule


def diff_sections(current: Mapping[str, Any], new: Mapping[str, Any]) -> dict[str, str]:
    """Which top-level sections an import or restore changes: added / removed / changed."""
    result: dict[str, str] = {}
    for key in sorted(set(current) | set(new)):
        if key not in current:
            result[key] = "added"
        elif key not in new:
            result[key] = "removed"
        elif current[key] != new[key]:
            result[key] = "changed"
    return result


class BackupStore:
    """The last ``MAX_BACKUPS`` snapshots, newest first."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self._backups: list[Backup] = []

    async def async_load(self) -> None:
        """Restore; malformed entries are dropped one by one."""
        raw = await self._store.async_load() or {}
        backups: list[Backup] = []
        for item in raw.get("backups", []):
            try:
                backups.append(Backup.from_dict(item))
            except KeyError, TypeError, ValueError:
                _LOGGER.debug("Dropping malformed backup")
        self._backups = backups[:MAX_BACKUPS]

    @callback
    def async_add(
        self, reason: str, options: Mapping[str, Any], schedule: Mapping[str, Any] | None
    ) -> Backup:
        """Snapshot now (copies taken at once, saved shortly after)."""
        backup = Backup(
            id=uuid4().hex[:12],
            created=dt_util.utcnow(),
            reason=reason,
            options=copy.deepcopy(dict(options)),
            schedule=copy.deepcopy(dict(schedule)) if schedule is not None else None,
        )
        self._backups = [backup, *self._backups][:MAX_BACKUPS]
        self._store.async_delay_save(self._as_dict, 1)
        return backup

    async def async_create(
        self, reason: str, options: Mapping[str, Any], schedule: Mapping[str, Any] | None
    ) -> Backup:
        """Snapshot and write it at once."""
        backup = self.async_add(reason, options, schedule)
        await self._store.async_save(self._as_dict())
        return backup

    def _as_dict(self) -> dict[str, Any]:
        return {"backups": [b.to_dict() for b in self._backups]}

    def list(self) -> list[Backup]:
        """Newest first."""
        return list(self._backups)

    def get(self, backup_id: str) -> Backup | None:
        """One backup by id."""
        return next((b for b in self._backups if b.id == backup_id), None)
