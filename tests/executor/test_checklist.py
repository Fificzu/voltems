"""Checklist before switching control on (D-105): each item, countdown, blockers."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.voltems.executor.checklist import (
    Blocker,
    ChecklistInputs,
    Item,
    blockers_of,
    build_checklist,
    quiet_remaining,
)

NOW = datetime(2026, 11, 14, 10, 0, tzinfo=UTC)
QUIET = timedelta(minutes=15)

READY = ChecklistInputs(
    now=NOW,
    unlocked=True,
    data_ok=True,
    tou_readable=True,
    change_in_progress=False,
    last_change=NOW - timedelta(hours=1),
    quiet=QUIET,
    snapshot_at=NOW - timedelta(minutes=30),
    confirmed=frozenset({Item.PROXMOX_SNAPSHOT, Item.PRESENT}),
    preview_writes=7,
)


def by_key(inputs: ChecklistInputs) -> dict[Item, dict[str, object]]:
    return {i.key: i.to_dict() for i in build_checklist(inputs)}


def test_everything_met_means_no_blockers_and_display_order() -> None:
    items = build_checklist(READY)
    assert [i.key for i in items] == list(Item)
    assert all(i.ok for i in items)
    assert blockers_of(items) == []
    preview = items[list(Item).index(Item.PREVIEW)]
    assert preview.info
    assert preview.params == {"writes": 7}
    assert [i.key for i in items if i.manual] == [Item.PROXMOX_SNAPSHOT, Item.PRESENT]


def test_nothing_met_blocks_with_every_reason_in_order() -> None:
    inputs = replace(
        READY,
        unlocked=False,
        data_ok=False,
        tou_readable=False,
        change_in_progress=True,
        snapshot_at=None,
        confirmed=frozenset(),
        preview_writes=0,
    )
    assert blockers_of(build_checklist(inputs)) == [
        Blocker.WRITES_LOCKED,
        Blocker.DATA_NOT_OK,
        Blocker.READBACK_INCOMPLETE,
        Blocker.EXTERNAL_CHANGES,
        Blocker.NO_RECENT_SNAPSHOT,
        Blocker.PROXMOX_NOT_CONFIRMED,
        Blocker.PRESENCE_NOT_CONFIRMED,
    ]


def test_preview_count_is_information_only() -> None:
    items = build_checklist(replace(READY, preview_writes=0))
    assert blockers_of(items) == []
    without = build_checklist(replace(READY, preview_writes=None))
    assert Item.PREVIEW not in {i.key for i in without}


@pytest.mark.parametrize(
    ("ago", "in_progress", "remaining"),
    [
        (None, False, timedelta(0)),  # never changed
        (timedelta(minutes=20), False, timedelta(0)),
        (timedelta(minutes=15), False, timedelta(0)),  # exactly at the end
        (timedelta(minutes=10), False, timedelta(minutes=5)),
        (timedelta(seconds=30), False, timedelta(minutes=14, seconds=30)),
        (timedelta(hours=2), True, QUIET),  # an open episode restarts the full wait
    ],
)
def test_quiet_countdown(ago: timedelta | None, in_progress: bool, remaining: timedelta) -> None:
    inputs = replace(
        READY,
        last_change=NOW - ago if ago is not None else None,
        change_in_progress=in_progress,
    )
    assert quiet_remaining(inputs) == remaining


def test_quiet_item_rounds_minutes_up() -> None:
    inputs = replace(READY, last_change=NOW - timedelta(minutes=10, seconds=30))
    quiet = by_key(inputs)[Item.QUIET]
    assert quiet["ok"] is False
    assert quiet["blocker"] == "external_changes"
    assert quiet["params"] == {"remaining_min": 5, "in_progress": False, "quiet_min": 15}


@pytest.mark.parametrize(
    ("age", "ok"),
    [
        (timedelta(hours=23, minutes=59), True),
        (timedelta(hours=24), True),
        (timedelta(hours=24, seconds=1), False),
        (timedelta(minutes=-5), False),  # from the future: clock skew, not trusted
    ],
)
def test_snapshot_must_be_from_the_last_24_hours(age: timedelta, ok: bool) -> None:
    item = by_key(replace(READY, snapshot_at=NOW - age))[Item.RECENT_SNAPSHOT]
    assert item["ok"] is ok


def test_manual_items_need_their_own_confirmation() -> None:
    inputs = replace(READY, confirmed=frozenset({Item.PRESENT}))
    assert blockers_of(build_checklist(inputs)) == [Blocker.PROXMOX_NOT_CONFIRMED]
