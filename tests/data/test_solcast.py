"""Solcast client, hourly aggregation, budget and schedule (D-047), on a real API response."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
import json
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
import pytest

from custom_components.voltems.data import solcast_source
from custom_components.voltems.data.solcast import (
    Estimate,
    Site,
    SolcastAuthError,
    SolcastBusyError,
    SolcastError,
    SolcastQuotaError,
    async_fetch_forecasts,
    async_fetch_sites,
    hourly_kwh,
    parse_forecasts,
    sum_sites,
)
from custom_components.voltems.data.solcast_source import (
    STORAGE_KEY,
    SolcastSettings,
    SolcastSource,
    SolcastStatus,
    is_due,
    slot_times,
    updates_per_day,
)

FIXTURE = (
    Path(__file__).resolve().parent.parent / "fixtures" / "solcast" / "forecasts_2026-11-05.json"
)
SITE = Site(resource_id="03a2-cacd-3385-227d", name="Dach", capacity_kw=12.0)
SETTINGS = SolcastSettings(api_key="test-key-0000", sites=(SITE,), daily_budget=4)


def _records() -> list[dict[str, Any]]:
    payload: dict[str, Any] = json.loads(FIXTURE.read_text())
    return list(payload["forecasts"])


# ── parsing and aggregation ─────────────────────────────────────────────


def test_parse_real_response() -> None:
    periods = parse_forecasts(_records())
    assert len(periods) == 145
    first = min(periods)
    assert first == datetime(2026, 11, 5, 11, 0, tzinfo=UTC)  # period_end 11:30 -> start 11:00
    assert periods[first] == Estimate(0.3424, 0.282, 0.4125)


@pytest.mark.parametrize(
    "record",
    [
        {"pv_estimate": 1, "pv_estimate10": 1, "pv_estimate90": 1},
        {"period_end": "x", "pv_estimate": 1, "pv_estimate10": 1, "pv_estimate90": 1},
        {
            "period_end": "2026-11-05T11:30:00Z",
            "pv_estimate": -1,
            "pv_estimate10": 0,
            "pv_estimate90": 0,
        },
        {
            "period_end": "2026-11-05T11:30:00Z",
            "pv_estimate": "a",
            "pv_estimate10": 0,
            "pv_estimate90": 0,
        },
        {
            "period_end": "2026-11-05T11:30:00Z",
            "period": "PT15M",
            "pv_estimate": 1,
            "pv_estimate10": 1,
            "pv_estimate90": 1,
        },
    ],
)
def test_invalid_records_are_dropped(record: dict[str, Any]) -> None:
    assert parse_forecasts([record]) == {}


def test_hourly_kwh_sums_half_hours() -> None:
    periods = parse_forecasts(_records())
    hours = hourly_kwh(
        periods, datetime(2026, 11, 5, 10, tzinfo=UTC), datetime(2026, 11, 5, 13, tzinfo=UTC)
    )
    assert hours[0] == (datetime(2026, 11, 5, 10, tzinfo=UTC), None)  # past: not returned
    eleven = hours[1][1]
    assert eleven is not None
    assert eleven.p50 == pytest.approx((0.3424 + 0.3474) / 2)
    assert eleven.p10 == pytest.approx((0.282 + 0.282) / 2)


def test_sites_are_summed_only_where_all_known() -> None:
    a = {datetime(2026, 11, 5, 11, tzinfo=UTC): Estimate(1, 1, 1)}
    b = {
        datetime(2026, 11, 5, 11, tzinfo=UTC): Estimate(2, 1, 3),
        datetime(2026, 11, 5, 12, tzinfo=UTC): Estimate(2, 1, 3),
    }
    assert sum_sites([a, b]) == {datetime(2026, 11, 5, 11, tzinfo=UTC): Estimate(3, 2, 4)}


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
        return self._payload


class _Session:
    def __init__(self, response: _Response) -> None:
        self.response = response
        self.calls: list[tuple[str, dict[str, str]]] = []

    def get(self, url: str, headers: dict[str, str], timeout: object = None) -> _Response:
        self.calls.append((url, headers))
        return self.response


async def test_key_goes_in_the_header_not_the_url() -> None:
    session = _Session(_Response(200, {"forecasts": _records()}))
    periods = await async_fetch_forecasts(session, "secret", SITE.resource_id)  # type: ignore[arg-type]
    assert len(periods) == 145
    url, headers = session.calls[0]
    assert "secret" not in url
    assert headers["Authorization"] == "Bearer secret"
    assert url.endswith(f"/rooftop_sites/{SITE.resource_id}/forecasts?format=json&hours=72")


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, SolcastAuthError),
        (403, SolcastAuthError),
        (429, SolcastBusyError),
        (500, SolcastError),
    ],
)
async def test_http_errors(status: int, error: type[Exception]) -> None:
    with pytest.raises(error):
        await async_fetch_forecasts(_Session(_Response(status, {})), "k", SITE.resource_id)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("payload", "error"),
    [
        # Body Solcast sends when the key's daily limit is used up (solcast_solar checks it).
        (
            {
                "response_status": {
                    "error_code": "TooManyRequests",
                    "message": "You have exceeded your free daily limit.",
                    "errors": [],
                }
            },
            SolcastQuotaError,
        ),
        (None, SolcastBusyError),
        ({"response_status": {"error_code": "Other"}}, SolcastBusyError),
        ("Try again later", SolcastBusyError),
    ],
)
async def test_429_quota_or_busy(payload: Any, error: type[Exception]) -> None:
    with pytest.raises(error):
        await async_fetch_forecasts(_Session(_Response(429, payload)), "k", SITE.resource_id)  # type: ignore[arg-type]


async def test_suspicious_resource_id_never_reaches_the_url() -> None:
    session = _Session(_Response(200, {"forecasts": []}))
    with pytest.raises(SolcastError):
        await async_fetch_forecasts(session, "k", "../../evil")  # type: ignore[arg-type]
    assert session.calls == []


async def test_fetch_sites() -> None:
    payload = {
        "sites": [
            {"resource_id": "03a2-cacd-3385-227d", "name": "Dom", "capacity": 12},
            {"resource_id": "bad id!", "name": "x"},
        ]
    }
    sites = await async_fetch_sites(_Session(_Response(200, payload)), "k")  # type: ignore[arg-type]
    assert sites == [Site(resource_id="03a2-cacd-3385-227d", name="Dom", capacity_kw=12.0)]


# ── schedule (pure) ─────────────────────────────────────────────────────

WARSAW_TZ = ZoneInfo("Europe/Warsaw")


def test_updates_per_day_depends_on_sites() -> None:
    assert updates_per_day(4, 1) == 4
    assert updates_per_day(4, 2) == 2
    assert updates_per_day(5, 2) == 2
    assert updates_per_day(4, 0) == 0


def test_six_updates_every_four_hours_from_four_am() -> None:
    slots = slot_times(date(2026, 11, 5), WARSAW_TZ, 6)
    local_hours = sorted(s.astimezone(WARSAW_TZ).hour for s in slots)
    assert local_hours == [0, 4, 8, 12, 16, 20]
    assert [s.astimezone(WARSAW_TZ).hour for s in slot_times(date(2026, 11, 5), WARSAW_TZ, 4)] == [
        4,
        10,
        16,
        22,
    ]
    assert slot_times(date(2026, 11, 5), WARSAW_TZ, 0) == []


def test_slots_follow_local_time_in_summer() -> None:
    slots = slot_times(date(2026, 7, 1), WARSAW_TZ, 6)
    assert slots[0] == datetime(2026, 6, 30, 22, 7, tzinfo=UTC)  # 00:07 CEST, off the full hour


def test_is_due_only_after_a_passed_slot() -> None:
    slots = slot_times(date(2026, 11, 5), WARSAW_TZ, 6)
    eight = datetime(2026, 11, 5, 7, 7, tzinfo=UTC)  # 08:07 local
    assert is_due(eight, slots, None)  # never fetched
    assert not is_due(eight + timedelta(minutes=10), slots, eight)
    assert is_due(eight + timedelta(hours=4), slots, eight)
    assert not is_due(eight + timedelta(hours=3, minutes=59), slots, eight)


# ── source with HA ──────────────────────────────────────────────────────


class _FakeApi:
    def __init__(self) -> None:
        self.calls = 0
        self.error: Exception | None = None

    async def fetch(self, _session: object, _key: str, _site: str) -> dict[datetime, Estimate]:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return parse_forecasts(_records())


@pytest.fixture
async def api(hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch) -> _FakeApi:
    await hass.config.async_set_time_zone("Europe/Warsaw")
    hass.config.latitude, hass.config.longitude = 53.4, 18.4
    fake = _FakeApi()
    monkeypatch.setattr(solcast_source, "async_fetch_forecasts", fake.fetch)
    return fake


async def _source(hass: HomeAssistant, settings: SolcastSettings = SETTINGS) -> SolcastSource:
    source = SolcastSource(hass, settings)
    await source.async_load()
    return source


async def test_first_configuration_fetches_once(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, api: _FakeApi
) -> None:
    freezer.move_to(datetime(2026, 11, 5, 11, 0, tzinfo=UTC))
    source = await _source(hass)
    await source.async_tick()
    await source.async_tick()
    assert api.calls == 1
    assert source.status is SolcastStatus.OK
    assert source.used_today() == 1
    hours = source.hours(
        datetime(2026, 11, 5, 11, tzinfo=UTC), datetime(2026, 11, 5, 12, tzinfo=UTC)
    )
    assert hours[0][1] is not None


async def test_restart_does_not_spend_requests(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    freezer: FrozenDateTimeFactory,
    api: _FakeApi,
) -> None:
    freezer.move_to(datetime(2026, 11, 5, 11, 0, tzinfo=UTC))
    first = await _source(hass)
    await first.async_tick()
    assert api.calls == 1

    # "Restart" a few minutes later: new object, same Store.
    freezer.tick(timedelta(minutes=7))
    second = await _source(hass)
    await second.async_tick()
    assert api.calls == 1
    assert second.used_today() == 1
    assert second.status is SolcastStatus.OK
    assert hass_storage[STORAGE_KEY]["data"]["budget"]["used"] == 1


async def test_budget_caps_requests_per_utc_day(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, api: _FakeApi
) -> None:
    settings = SolcastSettings(api_key="k", sites=(SITE,), daily_budget=2)
    freezer.move_to(datetime(2026, 11, 5, 5, 0, tzinfo=UTC))  # before sunrise
    source = await _source(hass, settings)
    await source.async_tick()  # first configuration
    for _ in range(24 * 12):
        freezer.tick(timedelta(minutes=5))
        await source.async_tick()
        if datetime.now(UTC) >= datetime(2026, 11, 5, 23, 0, tzinfo=UTC):
            break
    assert api.calls == 2  # budget 2: first fetch + one slot, nothing more that day


async def test_answered_errors_count_against_the_budget(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, api: _FakeApi
) -> None:
    # 20.12 review: an answered request with a bad payload (or a 5xx) may count at Solcast,
    # but was never counted here; a network error never reached Solcast.
    freezer.move_to(datetime(2026, 11, 5, 11, 0, tzinfo=UTC))
    source = await _source(hass)
    api.error = SolcastError("unexpected payload", answered=True)
    await source.async_tick()
    assert source.status is SolcastStatus.ERROR
    assert source.used_today() == 1
    freezer.tick(timedelta(hours=5))
    api.error = SolcastError("timeout")
    await source.async_tick()
    assert source.used_today() == 1


async def test_quota_blocks_until_utc_midnight(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, api: _FakeApi
) -> None:
    freezer.move_to(datetime(2026, 11, 5, 11, 0, tzinfo=UTC))
    source = await _source(hass)
    api.error = SolcastQuotaError("HTTP 429")
    await source.async_tick()
    assert source.status is SolcastStatus.RATE_LIMITED
    api.error = None
    freezer.tick(timedelta(hours=4))
    await source.async_tick()
    assert api.calls == 1


async def test_bad_key_stops_updates(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, api: _FakeApi
) -> None:
    freezer.move_to(datetime(2026, 11, 5, 11, 0, tzinfo=UTC))
    source = await _source(hass)
    api.error = SolcastAuthError("HTTP 401")
    await source.async_tick()
    freezer.tick(timedelta(days=1))
    await source.async_tick()
    assert api.calls == 1
    assert source.status is SolcastStatus.AUTH_ERROR


async def test_merge_keeps_past_periods(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    api: _FakeApi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    freezer.move_to(datetime(2026, 11, 5, 9, 0, tzinfo=UTC))
    morning = {
        datetime(2026, 11, 5, 9, 0, tzinfo=UTC): Estimate(1, 1, 1),
        datetime(2026, 11, 5, 9, 30, tzinfo=UTC): Estimate(1, 1, 1),
        datetime(2026, 11, 5, 11, 0, tzinfo=UTC): Estimate(9, 9, 9),
    }

    async def _morning(_s: object, _k: str, _site: str) -> dict[datetime, Estimate]:
        return morning

    monkeypatch.setattr(solcast_source, "async_fetch_forecasts", _morning)
    source = await _source(hass)
    await source.async_tick()

    monkeypatch.setattr(solcast_source, "async_fetch_forecasts", api.fetch)
    freezer.move_to(datetime(2026, 11, 5, 11, 0, tzinfo=UTC))
    source._state.last_fetch = datetime(2026, 11, 5, 6, 0, tzinfo=UTC)  # a slot passed since
    await source.async_tick()
    hours = dict(
        source.hours(datetime(2026, 11, 5, 9, tzinfo=UTC), datetime(2026, 11, 5, 12, tzinfo=UTC))
    )
    nine = hours[datetime(2026, 11, 5, 9, tzinfo=UTC)]
    assert nine == Estimate(1, 1, 1)  # kept from the morning fetch
    eleven = hours[datetime(2026, 11, 5, 11, tzinfo=UTC)]
    assert eleven is not None
    assert eleven.p50 != 9  # replaced by the newer fetch


def test_settings_validation() -> None:
    raw = SETTINGS.to_dict()
    assert SolcastSettings.from_dict(raw) == SETTINGS
    with pytest.raises(ValueError, match="budget"):
        SolcastSettings.from_dict({**raw, "daily_budget": 0})


async def test_next_update_is_the_next_four_hour_slot(hass: HomeAssistant, api: _FakeApi) -> None:
    source = await _source(hass)
    nxt = source.next_update(datetime(2026, 11, 5, 11, 5, tzinfo=UTC))  # 12:05 local
    assert nxt == datetime(2026, 11, 5, 15, 7, tzinfo=UTC)  # 16:07 local


class _Scripted:
    """Answers per call: an exception to raise, or None for a successful forecast."""

    def __init__(self, *answers: Exception | None) -> None:
        self.answers = list(answers)
        self.sites: list[str] = []

    async def fetch(self, _session: object, _key: str, site: str) -> dict[datetime, Estimate]:
        self.sites.append(site)
        answer = self.answers.pop(0) if self.answers else None
        if answer is not None:
            raise answer
        return parse_forecasts(_records())


def _status(source: SolcastSource) -> SolcastStatus:
    # A call, so mypy does not narrow the status across ticks.
    return source.status


async def _ticks(source: SolcastSource, freezer: FrozenDateTimeFactory, minutes: int) -> None:
    for _ in range(minutes // 5):
        freezer.tick(timedelta(minutes=5))
        await source.async_tick()


async def test_busy_429_is_retried_and_not_counted(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    api: _FakeApi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 6.11.2026 10:00: Solcast answered "busy" for minutes; solcast_solar still showed 2/6.
    freezer.move_to(datetime(2026, 11, 5, 11, 0, tzinfo=UTC))
    scripted = _Scripted(SolcastBusyError("busy"), SolcastBusyError("busy"), None)
    monkeypatch.setattr(solcast_source, "async_fetch_forecasts", scripted.fetch)
    source = await _source(hass)
    await source.async_tick()
    assert _status(source) is SolcastStatus.BUSY
    assert source.used_today() == 0
    await _ticks(source, freezer, 5)  # retry 1 after 5 min: busy again
    assert len(scripted.sites) == 2
    await _ticks(source, freezer, 5)  # retry 2 waits 10 min
    assert len(scripted.sites) == 2
    await _ticks(source, freezer, 5)
    assert len(scripted.sites) == 3
    assert _status(source) is SolcastStatus.OK
    assert source.used_today() == 1


async def test_busy_gives_up_until_the_next_slot(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    api: _FakeApi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    freezer.move_to(datetime(2026, 11, 5, 11, 0, tzinfo=UTC))
    scripted = _Scripted(*(SolcastBusyError("busy") for _ in range(5)))
    monkeypatch.setattr(solcast_source, "async_fetch_forecasts", scripted.fetch)
    source = await _source(hass)
    await source.async_tick()
    await _ticks(source, freezer, 60)
    assert len(scripted.sites) == 5  # first try + 4 retries (5, 10, 15, 20 min)
    assert source.status is SolcastStatus.ERROR
    assert source.used_today() == 0


async def test_busy_retry_survives_a_restart(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    api: _FakeApi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    freezer.move_to(datetime(2026, 11, 5, 11, 0, tzinfo=UTC))
    scripted = _Scripted(SolcastBusyError("busy"), None)
    monkeypatch.setattr(solcast_source, "async_fetch_forecasts", scripted.fetch)
    first = await _source(hass)
    await first.async_tick()
    second = await _source(hass)  # restart before the retry
    await _ticks(second, freezer, 5)
    assert len(scripted.sites) == 2
    assert second.status is SolcastStatus.OK


async def test_only_unfetched_sites_are_retried(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    api: _FakeApi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    other = Site(resource_id="aaaa-bbbb-cccc-dddd", name="Garaż", capacity_kw=3.0)
    settings = SolcastSettings(api_key="k", sites=(SITE, other), daily_budget=6)
    freezer.move_to(datetime(2026, 11, 5, 11, 0, tzinfo=UTC))
    scripted = _Scripted(None, SolcastBusyError("busy"), None)
    monkeypatch.setattr(solcast_source, "async_fetch_forecasts", scripted.fetch)
    source = await _source(hass, settings)
    await source.async_tick()
    await _ticks(source, freezer, 5)
    assert scripted.sites == [SITE.resource_id, other.resource_id, other.resource_id]
    assert source.used_today() == 2


async def test_next_update_respects_the_block_and_the_budget(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, api: _FakeApi
) -> None:
    freezer.move_to(datetime(2026, 11, 6, 9, 1, tzinfo=UTC))
    source = await _source(hass)
    api.error = SolcastQuotaError("HTTP 429")
    await source.async_tick()
    # Blocked until UTC midnight (01:00 local): the next real update is 04:07 local.
    assert source.next_update() == datetime(2026, 11, 7, 3, 7, tzinfo=UTC)
    api.error = SolcastAuthError("HTTP 401")
    freezer.move_to(datetime(2026, 11, 7, 3, 10, tzinfo=UTC))
    await source.async_tick()
    assert source.next_update() is None
