"""Transactional ToU write: diff -> order -> write -> readback -> rollback (03).

1. Preconditions: no other transaction, complete 6/6 readback.
2. Diff against the physical program: only differing fields are written.
3. Start times first (in ``write_order``), then SOC, power and charge, slot by slot.
4. Every write goes through the guard and is confirmed by readback with a timeout. A start
   time is only written once the add-on offers it (its window was republished); when the
   window never comes the field is not written at all (``time_window_stale``, D-128).
5. Any refusal or timeout rolls back the fields written in this transaction, newest first.

In E4a this runs only against the simulator (D-058).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final, Protocol

from ..adapter.mapping import EntitySnapshot
from ..adapter.tou import ToUEntities, read_program
from ..planner.model import ToUProgram, parse_hmm
from .guard import (
    Guard,
    GuardRejected,
    Rejection,
    Transaction,
    TransactionBusy,
    TransactionLock,
    WriteRequest,
)
from .write_order import WriteOrderError, plan_time_writes

DEFAULT_READBACK_TIMEOUT: Final = 30.0
# The add-on did not offer the start time in time: its window was not republished (D-128).
TIME_WINDOW_STALE: Final = "time_window_stale"
TXN_KIND: Final = "tou"
# The day's writes leave no room for this transaction and its rollback.
DAILY_LIMIT: Final = Rejection.DAILY_LIMIT.value


class InverterIO(Protocol):
    """Read access to the inverter entities plus waiting for a state."""

    def read(self, entity_id: str) -> EntitySnapshot | None:
        """Return the current snapshot of an entity."""

    async def async_wait_for(
        self, entity_id: str, predicate: Callable[[EntitySnapshot | None], bool]
    ) -> None:
        """Return once ``predicate`` holds for the entity (callers bound it with a timeout)."""


class TxnStatus(StrEnum):
    """Outcome of a transaction."""

    COMMITTED = "committed"
    NOTHING_TO_DO = "nothing_to_do"
    REJECTED = "rejected"  # refused before any write
    ROLLED_BACK = "rolled_back"
    FAILED = "failed"  # rollback incomplete: inverter state is mixed (escalate)


@dataclass(frozen=True, slots=True)
class FieldWrite:
    """One planned field change; ``kind`` decides how it is written and confirmed."""

    field: str
    entity_id: str
    kind: str  # "time" | "number" | "select"
    before: int | str
    after: int | str


@dataclass(frozen=True, slots=True)
class TxnResult:
    """What happened, for the audit log and the UI."""

    status: TxnStatus
    reason: str | None = None
    written: tuple[FieldWrite, ...] = ()
    rolled_back: tuple[FieldWrite, ...] = ()


def plan_field_writes(
    current: ToUProgram, target: ToUProgram, entities: ToUEntities
) -> list[FieldWrite]:
    """All writes taking ``current`` to ``target``, in a valid order (times first)."""
    if len(current.slots) != len(target.slots) or len(target.slots) != len(entities.slots):
        msg = "program sizes differ"
        raise WriteOrderError(msg)
    # `before` of a time write is the slot's start just before that write (a slot may move
    # twice when a detour is needed), so a newest-first rollback replays valid windows.
    times = list(current.times)
    ordered: list[FieldWrite] = []
    for w in plan_time_writes(current.times, target.times):
        entity = entities.slots[w.slot].time
        ordered.append(
            FieldWrite(f"prog{w.slot + 1}_time", entity, "time", times[w.slot], w.minute)
        )
        times[w.slot] = w.minute
    for index, (now, want, ents) in enumerate(
        zip(current.slots, target.slots, entities.slots, strict=True), start=1
    ):
        if now.soc != want.soc:
            ordered.append(
                FieldWrite(f"prog{index}_capacity", ents.capacity, "number", now.soc, want.soc)
            )
        if now.power_w != want.power_w:
            ordered.append(
                FieldWrite(f"prog{index}_power", ents.power, "number", now.power_w, want.power_w)
            )
        if now.charge != want.charge:
            ordered.append(
                FieldWrite(
                    f"prog{index}_charge",
                    ents.charge,
                    "select",
                    entities.charge_option(now.charge),
                    entities.charge_option(want.charge),
                )
            )
    return ordered


def _time_option(snapshot: EntitySnapshot | None, minute: int) -> str | None:
    """Find the add-on's own spelling of ``minute`` among the offered options."""
    if snapshot is None:
        return None
    options = snapshot.attributes.get("options")
    if not isinstance(options, list):
        return None
    return next((o for o in options if isinstance(o, str) and parse_hmm(o) == minute), None)


def _matches(kind: str, value: int | str) -> Callable[[EntitySnapshot | None], bool]:
    def check(snapshot: EntitySnapshot | None) -> bool:
        if snapshot is None:
            return False
        if kind == "time":
            return parse_hmm(snapshot.state) == value
        if kind == "number":
            try:
                return abs(float(snapshot.state) - float(value)) < 1e-6
            except ValueError:
                return False
        return snapshot.state == value

    return check


class ToUWriter:
    """Runs ToU transactions through the guard."""

    def __init__(
        self,
        *,
        guard: Guard,
        lock: TransactionLock,
        io: InverterIO,
        entities: ToUEntities,
        readback_timeout: float = DEFAULT_READBACK_TIMEOUT,
    ) -> None:
        self._guard = guard
        self._lock = lock
        self._io = io
        self._entities = entities
        self._timeout = readback_timeout

    async def _wait(
        self, entity_id: str, predicate: Callable[[EntitySnapshot | None], bool]
    ) -> bool:
        try:
            async with asyncio.timeout(self._timeout):
                await self._io.async_wait_for(entity_id, predicate)
        except TimeoutError:
            return False
        return True

    async def _apply(self, write: FieldWrite, value: int | str, txn: Transaction) -> None:
        """Write one field and wait for readback; raises on refusal or timeout."""
        if write.kind == "time":
            minute = int(value)
            # The add-on republishes a slot's window after each neighbour write.
            offered = await self._wait(
                write.entity_id, lambda s: _time_option(s, minute) is not None
            )
            option = _time_option(self._io.read(write.entity_id), minute) if offered else None
            if option is None:
                # The add-on did not republish the window (D-128): writing would only be
                # refused as "not an option", so stop here with the real cause.
                raise WindowNotOffered(write, minute)
            source: float | str = option
        elif write.kind == "number":
            source = float(value)
        else:
            source = str(value)
        await self._guard.async_write(WriteRequest(write.field, write.entity_id, source), txn)
        if not await self._wait(write.entity_id, _matches(write.kind, value)):
            raise ReadbackTimeout(write)

    async def _rollback(self, done: Sequence[FieldWrite], txn: Transaction) -> list[FieldWrite]:
        """Restore ``done`` newest first; returns what could not be restored."""
        failed: list[FieldWrite] = []
        for write in reversed(done):
            if _matches(write.kind, write.before)(self._io.read(write.entity_id)):
                continue
            try:
                await self._apply(write, write.before, txn)
            except GuardRejected, ReadbackTimeout, WindowNotOffered:
                failed.append(write)
        return failed

    async def async_write(self, target: ToUProgram) -> TxnResult:
        """Bring the physical program to ``target`` in one transaction."""
        try:
            txn = self._lock.begin(TXN_KIND)
        except TransactionBusy:
            return TxnResult(TxnStatus.REJECTED, "busy")
        try:
            return await self._run(target, txn)
        finally:
            self._lock.end(txn)

    async def _run(self, target: ToUProgram, txn: Transaction) -> TxnResult:
        current = read_program(self._io.read, self._entities)
        if current is None:
            return TxnResult(TxnStatus.REJECTED, "readback_incomplete")
        try:
            plan = plan_field_writes(current, target, self._entities)
        except WriteOrderError:
            return TxnResult(TxnStatus.REJECTED, "write_order")
        if not plan:
            return TxnResult(TxnStatus.NOTHING_TO_DO)
        if not self._guard.has_budget(len(plan)):
            return TxnResult(TxnStatus.REJECTED, DAILY_LIMIT)
        done: list[FieldWrite] = []
        for write in plan:
            try:
                await self._apply(write, write.after, txn)
            except GuardRejected as err:
                reason = err.reason.value
            except WindowNotOffered:
                reason = TIME_WINDOW_STALE
            except ReadbackTimeout:
                # The value may still land later: roll it back too.
                done.append(write)
                reason = "readback_timeout"
            else:
                done.append(write)
                continue
            if not done:
                return TxnResult(TxnStatus.REJECTED, reason)
            failed = await self._rollback(done, txn)
            status = TxnStatus.FAILED if failed else TxnStatus.ROLLED_BACK
            restored = tuple(w for w in done if w not in failed)
            return TxnResult(status, reason, tuple(done), restored)
        return TxnResult(TxnStatus.COMMITTED, None, tuple(done))


class ReadbackTimeout(Exception):
    """The inverter did not confirm a written value in time."""

    def __init__(self, write: FieldWrite) -> None:
        super().__init__(f"{write.entity_id} != {write.after!r}")
        self.write = write


class WindowNotOffered(Exception):
    """The add-on never offered a start time: its window was not republished (D-128)."""

    def __init__(self, write: FieldWrite, minute: int) -> None:
        super().__init__(f"{write.entity_id}: {minute} not offered")
        self.write = write
