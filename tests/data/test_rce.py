"""PSE RCE parsing, hourly aggregation and client paging (D-039), on real API responses."""

from __future__ import annotations

from datetime import UTC, date, datetime
import json
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import aiohttp
import pytest

from custom_components.voltems.data.rce import (
    BASE_URL,
    RceError,
    async_fetch_day,
    day_url,
    expected_quarters,
    hourly,
    local_day_bounds,
    parse_records,
)

WARSAW = ZoneInfo("Europe/Warsaw")
FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "rce"


def _records(day: str) -> list[dict[str, Any]]:
    payload: dict[str, Any] = json.loads((FIXTURES / f"{day}.json").read_text())
    return list(payload["value"])


@pytest.mark.parametrize(
    ("day", "quarters", "hours"),
    [
        ("2026-11-05", 96, 24),
        ("2026-10-25", 100, 25),  # autumn DST: local fields say "02a:15"
        ("2026-03-29", 92, 23),  # spring DST: local fields say "02:00 - 03:15"
    ],
)
def test_real_days_aggregate_to_complete_hours(day: str, quarters: int, hours: int) -> None:
    parsed = parse_records(_records(day))
    business_day = date.fromisoformat(day)
    assert len(parsed) == quarters == expected_quarters(business_day, WARSAW)

    start, end = local_day_bounds(business_day, WARSAW)
    result = hourly(parsed, start, end)
    assert len(result) == hours
    assert all(h.complete for h in result)


def test_hour_is_the_mean_of_its_quarters() -> None:
    parsed = parse_records(_records("2026-11-05"))
    start, end = local_day_bounds(date(2026, 11, 5), WARSAW)
    first = hourly(parsed, start, end)[0]
    assert first.start == datetime(2026, 11, 4, 23, 0, tzinfo=UTC)  # 00:00 local
    assert first.pln_mwh == pytest.approx((989.7 + 909.86 + 913.84 + 847.11) / 4)


def test_quarter_key_is_the_start_from_utc_end() -> None:
    parsed = parse_records([{"dtime_utc": "2026-11-04 23:15:00", "rce_pln": 989.7}])
    assert parsed == {datetime(2026, 11, 4, 23, 0, tzinfo=UTC): 989.7}


def test_negative_prices_are_kept() -> None:
    parsed = parse_records(_records("2026-10-25"))
    assert min(parsed.values()) == pytest.approx(-11.26)


@pytest.mark.parametrize(
    "record",
    [
        {"rce_pln": 100.0},
        {"dtime_utc": "2026-11-04 23:15:00"},
        {"dtime_utc": "garbage", "rce_pln": 100.0},
        {"dtime_utc": "2026-11-04 23:15:00", "rce_pln": "abc"},
        {"dtime_utc": "2026-11-04 23:15:00", "rce_pln": None},
        {"dtime_utc": "2026-11-04 23:15:00", "rce_pln": float("nan")},
    ],
)
def test_invalid_records_are_dropped(record: dict[str, Any]) -> None:
    assert parse_records([record]) == {}


def test_missing_quarter_makes_the_hour_incomplete() -> None:
    parsed = parse_records(_records("2026-11-05"))
    del parsed[datetime(2026, 11, 4, 23, 30, tzinfo=UTC)]
    start, end = local_day_bounds(date(2026, 11, 5), WARSAW)
    first, second = hourly(parsed, start, end)[:2]
    assert not first.complete
    assert first.pln_mwh is None
    assert first.quarters == 3
    assert second.complete


# ── client ──────────────────────────────────────────────────────────────


class _Response:
    def __init__(self, status: int, payload: Any) -> None:
        self.status = status
        self._payload = payload

    async def __aenter__(self) -> _Response:
        return self

    async def __aexit__(self, *_args: object) -> None:
        return None

    async def json(self, content_type: str | None = None) -> Any:
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class _Session:
    """Minimal stand-in for aiohttp.ClientSession.get used by the client."""

    def __init__(self, pages: dict[str, _Response]) -> None:
        self.pages = pages
        self.requested: list[str] = []

    def get(self, url: str, timeout: object = None) -> _Response:
        self.requested.append(url)
        if url not in self.pages:
            raise aiohttp.ClientConnectionError("no route")
        return self.pages[url]


async def _fetch(session: _Session, day: date) -> dict[datetime, float]:
    return await async_fetch_day(session, day)  # type: ignore[arg-type]


async def test_client_follows_next_link() -> None:
    records = _records("2026-11-05")
    second = f"{BASE_URL}?$after=abc"
    session = _Session(
        {
            day_url(date(2026, 11, 5)): _Response(200, {"value": records[:60], "nextLink": second}),
            second: _Response(200, {"value": records[60:]}),
        }
    )
    parsed = await _fetch(session, date(2026, 11, 5))
    assert len(parsed) == 96
    assert len(session.requested) == 2


async def test_client_refuses_next_link_to_another_host() -> None:
    session = _Session(
        {
            day_url(date(2026, 11, 5)): _Response(
                200, {"value": [], "nextLink": "https://evil.example/api"}
            )
        }
    )
    with pytest.raises(RceError):
        await _fetch(session, date(2026, 11, 5))


async def test_unpublished_day_is_empty() -> None:
    session = _Session({day_url(date(2026, 11, 6)): _Response(200, {"value": []})})
    assert await _fetch(session, date(2026, 11, 6)) == {}


@pytest.mark.parametrize(
    "response",
    [
        _Response(500, {}),
        _Response(200, ["not", "a", "dict"]),
        _Response(200, {"value": "nope"}),
        _Response(200, ValueError("bad json")),
    ],
)
async def test_errors_raise_rce_error(response: _Response) -> None:
    session = _Session({day_url(date(2026, 11, 5)): response})
    with pytest.raises(RceError):
        await _fetch(session, date(2026, 11, 5))


async def test_connection_error_raises_rce_error() -> None:
    with pytest.raises(RceError):
        await _fetch(_Session({}), date(2026, 11, 5))
