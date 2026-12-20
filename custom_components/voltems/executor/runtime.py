"""Global inverter parameters at hour boundaries (03 "runtime.py", D-059, D-096).

Work mode, PV export, export limit, charge/discharge currents and grid charging are global, not
part of a ToU slot, so they follow the plan hour by hour. Only differing fields are written
(diff-only), every write goes through the guard and is confirmed by readback; a refusal or a
timeout rolls back what this run wrote, newest first.

"Stop selling at SOC": in a selling hour the work mode falls back to normal once
the battery is at the stop SOC, or when the SOC is unknown (fail-closed).

Write order keeps the risky state for last: leaving "selling first" happens before anything
else, entering it after the export limit and the switches are in place.

E4b prepared on a dry run (D-094): tested on the simulator; on HA the guard's sink refuses.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
import math
from typing import Final

from ..adapter.codec import CodecError, encode
from ..adapter.fields import catalog
from ..adapter.mapping import EntitySnapshot, FieldMapping
from ..adapter.tou import Value
from ..planner.instruction import RUNTIME_FIELDS
from ..planner.model import RuntimeState, WorkMode
from .guard import (
    Guard,
    GuardRejected,
    Rejection,
    Transaction,
    TransactionBusy,
    TransactionLock,
    WriteRequest,
)
from .tou_writer import InverterIO

DEFAULT_READBACK_TIMEOUT: Final = 30.0
TXN_KIND: Final = "runtime"
NUMBER_TOLERANCE: Final = 1e-6


class RuntimeStatus(StrEnum):
    """Outcome of a runtime run."""

    APPLIED = "applied"
    NOTHING_TO_DO = "nothing_to_do"
    REJECTED = "rejected"  # refused before any write
    ROLLED_BACK = "rolled_back"
    FAILED = "failed"  # rollback incomplete: mixed state (escalate)


@dataclass(frozen=True, slots=True)
class RuntimeWrite:
    """One global field to change: canonical ``before``/``after`` and the source values."""

    field: str
    entity_id: str
    before: Value
    after: Value
    source_before: float | str | bool
    source_after: float | str | bool


@dataclass(frozen=True, slots=True)
class RuntimeResult:
    """What a run did."""

    status: RuntimeStatus
    reason: str | None = None
    written: tuple[RuntimeWrite, ...] = ()


class RuntimePlanError(Exception):
    """The current state cannot be read or a field is not mapped (fail-closed: no writes)."""


def with_day_constants(state: RuntimeState, day: Sequence[RuntimeState]) -> RuntimeState:
    """Fill the fields not relevant this hour with the day's single value ("set once", D-137).

    The grid charge current matters only in grid-charge hours. A draft with one current for all
    of them showed it under "set once" as different from the inverter (the previous draft's
    75 A) until the first charge hour, while a send wrote nothing. A field with several values
    over the day keeps changing at the hours it is set for.
    """
    changes: dict[str, object] = {}
    for attr, _name in RUNTIME_FIELDS:
        if getattr(state, attr) is not None:
            continue
        known = {getattr(s, attr) for s in day} - {None}
        if len(known) == 1:
            changes[attr] = known.pop()
    return replace(state, **changes) if changes else state  # type: ignore[arg-type]


def effective_state(state: RuntimeState, soc: float | None, normal: WorkMode) -> RuntimeState:
    """Apply "stop selling at SOC": back to normal work at the stop SOC or with SOC unknown."""
    if state.work_mode is not WorkMode.SELLING_FIRST:
        return state
    if soc is not None and (state.sell_stop_soc is None or soc > state.sell_stop_soc):
        return state
    return replace(state, work_mode=normal)


def _target(state: RuntimeState, attr: str) -> Value | None:
    value = getattr(state, attr)
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        return str(value)
    return float(value)


def _same(want: Value, have: Value | None) -> bool:
    if isinstance(want, float) and isinstance(have, int | float) and not isinstance(have, bool):
        return math.isclose(want, have, abs_tol=NUMBER_TOLERANCE)
    return want == have


_DEFINITIONS: Final = catalog(1)


def _source(name: str, value: Value, mapping: FieldMapping) -> float | str | bool:
    """Source value of a global field (an option, on/off, a number; D-158 codec)."""
    try:
        return encode(_DEFINITIONS[name], mapping.entity_id, mapping.values, value)
    except CodecError as err:
        raise RuntimePlanError(str(err)) from err


def _order(write: RuntimeWrite) -> int:
    if write.field == "work_mode":
        return 3 if write.after == WorkMode.SELLING_FIRST.value else 0
    if isinstance(write.after, bool):  # canonical: a switch or an on/off select alike
        return 2
    return 1


def plan_runtime_writes(
    state: RuntimeState,
    current: Mapping[str, Value | None],
    fields: Mapping[str, FieldMapping],
) -> list[RuntimeWrite]:
    """Plan the writes that bring the global fields to ``state``, in a safe order.

    ``current`` holds the canonical values read now (the ToU monitor's). Raises
    ``RuntimePlanError`` when a needed field is unmapped or unreadable: never guessed.
    """
    writes: list[RuntimeWrite] = []
    for attr, name in RUNTIME_FIELDS:
        want = _target(state, attr)
        if want is None:
            continue  # not relevant this hour: left as it is
        mapping = fields.get(name)
        have = current.get(name)
        if mapping is None:
            msg = f"field not mapped: {name}"
            raise RuntimePlanError(msg)
        if have is None:
            msg = f"field unreadable: {name}"
            raise RuntimePlanError(msg)
        if _same(want, have):
            continue
        writes.append(
            RuntimeWrite(
                name,
                mapping.entity_id,
                have,
                want,
                _source(name, have, mapping),
                _source(name, want, mapping),
            )
        )
    return sorted(writes, key=_order)


def _confirms(value: float | str | bool) -> Callable[[EntitySnapshot | None], bool]:
    def check(snapshot: EntitySnapshot | None) -> bool:
        if snapshot is None:
            return False
        if isinstance(value, bool):
            return snapshot.state == ("on" if value else "off")
        if isinstance(value, float | int):
            try:
                return math.isclose(float(snapshot.state), value, abs_tol=NUMBER_TOLERANCE)
            except ValueError:
                return False
        return snapshot.state == value

    return check


class ReadbackTimeout(Exception):
    """The inverter did not confirm a global value in time."""


class RuntimeApplier:
    """Applies one hour's global parameters through the guard (one transaction per run)."""

    def __init__(
        self,
        *,
        guard: Guard,
        lock: TransactionLock,
        io: InverterIO,
        fields: Mapping[str, FieldMapping],
        readback_timeout: float = DEFAULT_READBACK_TIMEOUT,
    ) -> None:
        self._guard = guard
        self._lock = lock
        self._io = io
        self._fields = fields
        self._timeout = readback_timeout

    async def _apply(
        self, write: RuntimeWrite, value: float | str | bool, txn: Transaction
    ) -> None:
        await self._guard.async_write(WriteRequest(write.field, write.entity_id, value), txn)
        try:
            async with asyncio.timeout(self._timeout):
                await self._io.async_wait_for(write.entity_id, _confirms(value))
        except TimeoutError as err:
            raise ReadbackTimeout(write.field) from err

    async def _rollback(self, done: Sequence[RuntimeWrite], txn: Transaction) -> list[RuntimeWrite]:
        failed: list[RuntimeWrite] = []
        for write in reversed(done):
            if _confirms(write.source_before)(self._io.read(write.entity_id)):
                continue
            try:
                await self._apply(write, write.source_before, txn)
            except GuardRejected, ReadbackTimeout:
                failed.append(write)
        return failed

    async def async_apply(
        self, state: RuntimeState, current: Mapping[str, Value | None]
    ) -> RuntimeResult:
        """Bring the global fields to ``state`` (already through ``effective_state``)."""
        try:
            plan = plan_runtime_writes(state, current, self._fields)
        except RuntimePlanError as err:
            return RuntimeResult(RuntimeStatus.REJECTED, str(err))
        if not plan:
            return RuntimeResult(RuntimeStatus.NOTHING_TO_DO)
        if not self._guard.has_budget(len(plan)):
            # Refused before any write: the limit must not cut off a rollback.
            return RuntimeResult(RuntimeStatus.REJECTED, Rejection.DAILY_LIMIT.value)
        try:
            txn = self._lock.begin(TXN_KIND)
        except TransactionBusy:
            return RuntimeResult(RuntimeStatus.REJECTED, "busy")
        try:
            return await self._run(plan, txn)
        finally:
            self._lock.end(txn)

    async def _run(self, plan: Sequence[RuntimeWrite], txn: Transaction) -> RuntimeResult:
        done: list[RuntimeWrite] = []
        for write in plan:
            try:
                await self._apply(write, write.source_after, txn)
            except GuardRejected as err:
                reason = err.reason.value
                if err.maybe_written:
                    done.append(write)  # the service was called: it may have landed
            except ReadbackTimeout:
                done.append(write)  # may still land later: roll it back too
                reason = "readback_timeout"
            else:
                done.append(write)
                continue
            if not done:
                return RuntimeResult(RuntimeStatus.REJECTED, reason)
            failed = await self._rollback(done, txn)
            status = RuntimeStatus.FAILED if failed else RuntimeStatus.ROLLED_BACK
            return RuntimeResult(status, reason, tuple(done))
        return RuntimeResult(RuntimeStatus.APPLIED, None, tuple(done))
