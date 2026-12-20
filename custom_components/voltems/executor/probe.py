"""Test write of one field (D-106): the first real write of E4b, step by step.

The user picks one observed inverter field and a value. VoltEMS shows the exact service call
(and the one that restores the previous value), and after confirmation writes it through the
guard, waits for the readback, then restores the previous value, also confirmed by readback.
The restore happens at once (default) or after a short observation (``HOLD_CHOICES``), e.g.
to watch a zero export limit; meanwhile the probe holds the transaction lock, so the 60 s
check and sends wait instead of repairing the test value away.

Values are in the source's own terms (the entity's option, number or on/off), so the preview
shows literally what is called. The guard checks range, options and the daily limit; the
probe adds one rule for holds: a slot SOC never below the reserve (D-106).

Outcomes: ``restored``, ``holding`` (written, restore pending), ``rejected`` (nothing
written), ``rolled_back`` (no readback, previous value restored) and ``failed`` (restore did
not succeed: the inverter may hold the test value; escalate).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
import math
from typing import Any, Final

from ..adapter.codec import time_state
from ..adapter.mapping import UNAVAILABLE_STATES, EntitySnapshot
from ..planner.model import parse_hmm
from .guard import (
    Guard,
    GuardRejected,
    Rejection,
    Transaction,
    TransactionBusy,
    TransactionLock,
    WriteRequest,
    WriteValue,
)
from .preview import service_call
from .tou_writer import InverterIO

TXN_KIND: Final = "probe"
DEFAULT_READBACK_TIMEOUT: Final = 30.0
HOLD_CHOICES: Final = (0, 5, 15, 30)  # minutes before the previous value is restored
NUMBER_TOLERANCE: Final = 1e-6
_DOMAINS: Final = ("number", "select", "switch", "time")


class ProbeStatus(StrEnum):
    """Outcome of a test write."""

    RESTORED = "restored"
    HOLDING = "holding"
    REJECTED = "rejected"
    ROLLED_BACK = "rolled_back"
    FAILED = "failed"


class ProbeError(StrEnum):
    """Why a test write cannot be planned (i18n slugs)."""

    UNKNOWN_FIELD = "unknown_field"
    UNREADABLE = "unreadable"
    WRONG_TYPE = "wrong_type"
    SAME_VALUE = "same_value"
    BAD_HOLD = "bad_hold"
    BELOW_RESERVE = "below_reserve"


class ProbePlanError(Exception):
    """The test write cannot be planned (nothing is written)."""

    def __init__(self, code: ProbeError) -> None:
        super().__init__(code.value)
        self.code = code


@dataclass(frozen=True, slots=True)
class ProbeField:
    """A field that may be test-written, as read now."""

    field: str
    entity_id: str
    domain: str
    state: str | None
    attributes: Mapping[str, Any]

    def to_dict(self) -> dict[str, Any]:
        """Serialise for the panel: only the range attributes (white list)."""
        attrs = {k: self.attributes[k] for k in ("min", "max", "step") if k in self.attributes}
        options = self.attributes.get("options")
        if isinstance(options, list):
            attrs["options"] = [str(o) for o in options]
        unit = self.attributes.get("unit_of_measurement")
        if isinstance(unit, str):
            attrs["unit"] = unit
        return {
            "field": self.field,
            "entity_id": self.entity_id,
            "domain": self.domain,
            "state": self.state,
            **attrs,
        }


@dataclass(frozen=True, slots=True)
class ProbePlan:
    """One write and the restore of the previous value."""

    field: str
    entity_id: str
    before: WriteValue
    after: WriteValue
    hold_min: int

    def calls(self) -> list[dict[str, Any]]:
        """Return the write and the restore as the exact HA service calls."""
        result: list[dict[str, Any]] = []
        for order, (role, value) in enumerate(
            (("write", self.after), ("restore", self.before)), start=1
        ):
            service, data = service_call(self.entity_id, value)
            result.append(
                {
                    "order": order,
                    "role": role,
                    "field": self.field,
                    "entity_id": self.entity_id,
                    "value": _text(value),
                    "service": service,
                    "data": data,
                }
            )
        return result

    def to_dict(self) -> dict[str, Any]:
        """Serialise for the panel and the Store."""
        return {
            "field": self.field,
            "entity_id": self.entity_id,
            "before": self.before,
            "after": self.after,
            "hold_min": self.hold_min,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ProbePlan:
        """Read a stored plan back (strict: raises on anything malformed, nothing is guessed)."""
        field, entity_id = data["field"], data["entity_id"]
        if not isinstance(field, str) or not isinstance(entity_id, str) or "." not in entity_id:
            msg = "malformed test write"
            raise ValueError(msg)
        domain = entity_id.split(".", 1)[0]
        if domain not in _DOMAINS:
            msg = f"test write on {domain}"
            raise ValueError(msg)
        return cls(
            field,
            entity_id,
            coerce_value(domain, data["before"]),
            coerce_value(domain, data["after"]),
            int(data["hold_min"]),
        )


def _text(value: WriteValue) -> str:
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def source_value(domain: str, state: str) -> WriteValue | None:
    """Return the entity state as a write value of its domain (``None`` when not usable)."""
    if state in UNAVAILABLE_STATES:
        return None
    if domain == "number":
        try:
            number = float(state)
        except ValueError:
            return None
        return number if math.isfinite(number) else None
    if domain == "switch":
        return {"on": True, "off": False}.get(state)
    if domain == "time":
        minute = parse_hmm(state)
        return time_state(minute) if minute is not None else None
    return state


def coerce_value(domain: str, raw: object) -> WriteValue:
    """Return the user value in the domain terms (strict: no guessing)."""
    if domain == "number" and isinstance(raw, int | float) and not isinstance(raw, bool):
        return float(raw)
    if domain == "select" and isinstance(raw, str):
        return raw
    if domain == "switch" and isinstance(raw, bool):
        return raw
    if domain == "time" and isinstance(raw, str) and (minute := parse_hmm(raw)) is not None:
        return time_state(minute)  # "5:30" -> "05:30:00", as the time entity shows it
    raise ProbePlanError(ProbeError.WRONG_TYPE)


def probe_fields(
    observed: Mapping[str, str], lookup: Callable[[str], EntitySnapshot | None]
) -> list[ProbeField]:
    """Every observed field on a write domain (``observed``: field -> entity id)."""
    fields: list[ProbeField] = []
    for name, entity_id in observed.items():
        domain = entity_id.split(".", 1)[0]
        if domain not in _DOMAINS:
            continue
        snapshot = lookup(entity_id)
        fields.append(
            ProbeField(
                name,
                entity_id,
                domain,
                snapshot.state if snapshot else None,
                dict(snapshot.attributes) if snapshot else {},
            )
        )
    return fields


def plan_probe(
    fields: Mapping[str, ProbeField],
    name: str,
    raw: object,
    hold_min: int,
    *,
    reserve_soc: float,
) -> ProbePlan:
    """Plan a test write of ``name`` to ``raw``; raises ``ProbePlanError`` (fail-closed)."""
    probe = fields.get(name)
    if probe is None:
        raise ProbePlanError(ProbeError.UNKNOWN_FIELD)
    if hold_min not in HOLD_CHOICES:
        raise ProbePlanError(ProbeError.BAD_HOLD)
    before = source_value(probe.domain, probe.state) if probe.state is not None else None
    if before is None:
        raise ProbePlanError(ProbeError.UNREADABLE)
    after = coerce_value(probe.domain, raw)
    if _same(before, after):
        raise ProbePlanError(ProbeError.SAME_VALUE)
    if (
        hold_min > 0
        and name.endswith("_capacity")
        and isinstance(after, float)
        and after < reserve_soc
    ):
        raise ProbePlanError(ProbeError.BELOW_RESERVE)
    return ProbePlan(name, probe.entity_id, before, after, hold_min)


def _same(a: WriteValue, b: WriteValue) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        return math.isclose(a, b, abs_tol=NUMBER_TOLERANCE)
    return a == b


def confirms(value: WriteValue) -> Callable[[EntitySnapshot | None], bool]:
    """Readback predicate: the entity shows ``value``."""

    def check(snapshot: EntitySnapshot | None) -> bool:
        if snapshot is None:
            return False
        if isinstance(value, bool):
            return snapshot.state == ("on" if value else "off")
        if isinstance(value, float):
            try:
                return math.isclose(float(snapshot.state), value, abs_tol=NUMBER_TOLERANCE)
            except ValueError:
                return False
        return snapshot.state == value

    return check


@dataclass(frozen=True, slots=True)
class ProbeResult:
    """What a test write did."""

    status: ProbeStatus
    plan: ProbePlan
    reason: str | None = None
    restore_at: datetime | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialise for the panel."""
        return {
            "status": self.status.value,
            "reason": self.reason,
            "restore_at": self.restore_at.isoformat() if self.restore_at else None,
            **self.plan.to_dict(),
        }


class ProbeRunner:
    """Runs one test write at a time through the guard (transaction ``probe``)."""

    def __init__(
        self,
        *,
        guard: Guard,
        lock: TransactionLock,
        io: InverterIO,
        readback_timeout: float = DEFAULT_READBACK_TIMEOUT,
    ) -> None:
        self._guard = guard
        self._lock = lock
        self._io = io
        self._timeout = readback_timeout
        self._held: tuple[ProbePlan, Transaction] | None = None

    @property
    def holding(self) -> ProbePlan | None:
        """The test write waiting for its restore, if any."""
        return self._held[0] if self._held else None

    async def _write(self, plan: ProbePlan, value: WriteValue, txn: Transaction) -> bool:
        """Write and wait for the readback; False on timeout (refusals raise)."""
        await self._guard.async_write(WriteRequest(plan.field, plan.entity_id, value), txn)
        try:
            async with asyncio.timeout(self._timeout):
                await self._io.async_wait_for(plan.entity_id, confirms(value))
        except TimeoutError:
            return False
        return True

    async def _restore(
        self, plan: ProbePlan, txn: Transaction, *, force: bool = False
    ) -> str | None:
        """Bring the previous value back; returns why it failed (``None`` = restored).

        ``force`` writes even when the entity already shows the previous value: after a
        readback timeout the test value may still land later.
        """
        if not force and confirms(plan.before)(self._io.read(plan.entity_id)):
            return None
        try:
            restored = await self._write(plan, plan.before, txn)
        except GuardRejected as err:
            return err.reason.value
        return None if restored else "readback_timeout"

    async def async_run(self, plan: ProbePlan) -> ProbeResult:
        """Write ``plan.after``, confirm it, then restore now or hold the lock until later."""
        if not self._guard.has_budget(1):
            # The restore must fit in the day's limit too.
            return ProbeResult(ProbeStatus.REJECTED, plan, Rejection.DAILY_LIMIT.value)
        try:
            txn = self._lock.begin(TXN_KIND)
        except TransactionBusy:
            return ProbeResult(ProbeStatus.REJECTED, plan, "busy")
        cause = "readback_timeout"
        try:
            confirmed = await self._write(plan, plan.after, txn)
        except GuardRejected as err:
            if not err.maybe_written:
                self._lock.end(txn)
                return ProbeResult(ProbeStatus.REJECTED, plan, err.reason.value)
            confirmed, cause = False, err.reason.value  # the service was called
        if not confirmed:
            # The value may still land later: restore it anyway.
            failed = await self._restore(plan, txn, force=True)
            self._lock.end(txn)
            if failed is None:
                return ProbeResult(ProbeStatus.ROLLED_BACK, plan, cause)
            return ProbeResult(ProbeStatus.FAILED, plan, f"{cause}, restore: {failed}")
        if plan.hold_min > 0:
            self._held = (plan, txn)
            return ProbeResult(ProbeStatus.HOLDING, plan)
        failed = await self._restore(plan, txn)
        self._lock.end(txn)
        if failed is None:
            return ProbeResult(ProbeStatus.RESTORED, plan)
        return ProbeResult(ProbeStatus.FAILED, plan, failed)

    async def async_restore(self, plan: ProbePlan) -> ProbeResult | None:
        """Write a stored plan's previous value back (after a restart during a hold, D-160).

        The caller checked that the entity still shows the test value. ``None``: another
        transaction runs, try again later.
        """
        try:
            txn = self._lock.begin(TXN_KIND)
        except TransactionBusy:
            return None
        try:
            failed = await self._restore(plan, txn)
        finally:
            self._lock.end(txn)
        if failed is None:
            return ProbeResult(ProbeStatus.RESTORED, plan)
        return ProbeResult(ProbeStatus.FAILED, plan, failed)

    async def async_release(self) -> ProbeResult | None:
        """Restore a held test write (end of the hold, "restore now", control off)."""
        if self._held is None:
            return None
        plan, txn = self._held
        self._held = None
        try:
            failed = await self._restore(plan, txn)
        finally:
            self._lock.end(txn)
        if failed is None:
            return ProbeResult(ProbeStatus.RESTORED, plan)
        return ProbeResult(ProbeStatus.FAILED, plan, failed)
