"""Contract: the simulator answers with the same JSON shape as the integration's handlers (D-148).

The same commands go to the real websocket handlers (Home Assistant test instance, Sunsynk
fixture) and to the simulator dispatcher; their payloads must have the same keys at every level
and the same kinds of values. ``None`` on either side matches anything (e.g. no Solcast in the
fixture), lists compare their first items.
"""

from __future__ import annotations

from datetime import date, datetime
import json
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant.typing import WebSocketGenerator

from custom_components.voltems import auto_plan
from sim.voltems_sim.config import SimConfig
from sim.voltems_sim.dispatch import Dispatcher
from sim.voltems_sim.engine import Engine, SimData

from ..conftest import async_setup_voltems
from ..test_auto_api import EARLY_IN_THE_HOUR, fake_collect

RCE = Path(__file__).parent.parent / "fixtures" / "rce" / "2026-11-05.json"
NOW = datetime(2026, 11, 9, 10, 1, tzinfo=ZoneInfo("UTC"))


def kind(value: Any) -> str:
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int | float):
        return "number"
    return type(value).__name__


# Maps keyed by data (field name -> value), not by schema: only their values are compared.
MAPS = (
    ".control_differences",
    ".runtime.constant",
    ".runtime.initial",
    "].set",
    "].plans",
    "].reason_params",
)


def mismatches(real: Any, sim: Any, path: str = "$") -> list[str]:
    """Places where the two payloads differ in shape."""
    if real is None or sim is None:
        return []
    if path.endswith(MAPS) and isinstance(real, dict) and isinstance(sim, dict):
        common = set(real) & set(sim)
        return [o for k in common for o in mismatches(real[k], sim[k], f"{path}.{k}")]
    if isinstance(real, dict) and isinstance(sim, dict):
        out = [f"{path}: keys {sorted(set(real) ^ set(sim))}"] if set(real) != set(sim) else []
        for key in set(real) & set(sim):
            out += mismatches(real[key], sim[key], f"{path}.{key}")
        return out
    if isinstance(real, list) and isinstance(sim, list):
        return mismatches(real[0], sim[0], f"{path}[0]") if real and sim else []
    return [] if kind(real) == kind(sim) else [f"{path}: {kind(real)} vs {kind(sim)}"]


def test_mismatches_finds_differences() -> None:
    assert mismatches({"a": 1, "b": [{"c": "x"}]}, {"a": 2.5, "b": [{"c": "y"}]}) == []
    assert mismatches({"a": 1}, {"a": 1, "b": 2}) == ["$: keys ['b']"]
    assert mismatches({"a": [{"c": 1}]}, {"a": [{"c": "1"}]}) == ["$.a[0].c: number vs str"]
    assert mismatches({"a": None}, {"a": {"x": 1}}) == []


async def call(ws: Any, type_: str, **data: Any) -> Any:
    await ws.send_json_auto_id({"type": f"voltems/{type_}", **data})
    response: dict[str, Any] = await ws.receive_json()
    assert response["success"] is True, response
    return response["result"]


@pytest.fixture
def dispatcher() -> Dispatcher:
    records = json.loads(RCE.read_text(encoding="utf-8"))["value"]
    engine = Engine(SimConfig(weather="sunny"), SimData(rce={date(2026, 11, 5): records}), NOW)
    return Dispatcher(engine)


@pytest.mark.freeze_time(EARLY_IN_THE_HOUR)
async def test_simulator_payloads_match_the_handlers(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
    monkeypatch: pytest.MonkeyPatch,
    dispatcher: Dispatcher,
) -> None:
    monkeypatch.setattr(auto_plan, "collect_hours", fake_collect)
    await async_setup_voltems(hass, sunsynk_device)
    feed = await hass_ws_client(hass)
    await feed.send_json_auto_id({"type": "voltems/subscribe"})
    assert (await feed.receive_json())["success"] is True
    real_subscribe = (await feed.receive_json())["event"]
    ws = await hass_ws_client(hass)

    real: dict[str, Any] = {
        "prices/get": await call(ws, "prices/get"),
        "forecast/get": await call(ws, "forecast/get"),
        "schedule/get": await call(ws, "schedule/get"),
        "auto/preview": await call(ws, "auto/preview"),
        "settings/get": await call(ws, "settings/get"),
        "settings/products": await call(ws, "settings/products", osd="enea"),
        "stats/get": await call(ws, "stats/get", period="week"),
    }
    await call(ws, "auto/mode", mode="auto")
    await hass.async_block_till_done()
    real["auto/get"] = await call(ws, "auto/get")
    real["auto/history"] = await call(ws, "auto/history")
    real["auto/review"] = await call(ws, "auto/review")
    assert real["auto/get"]["plan"] is not None
    assert real["auto/preview"]["status"] == "ok"

    sim: dict[str, Any] = {}
    dispatcher.engine.mode = "manual"
    for command in ("prices/get", "forecast/get", "schedule/get", "auto/preview", "settings/get"):
        sim[command] = dispatcher.handle({"type": f"voltems/{command}"})
    sim["settings/products"] = dispatcher.handle(
        {"type": "voltems/settings/products", "osd": "enea"}
    )
    sim["stats/get"] = dispatcher.handle({"type": "voltems/stats/get", "period": "week"})
    dispatcher.engine.mode = "auto"
    sim["auto/get"] = dispatcher.handle({"type": "voltems/auto/get"})
    sim["auto/history"] = dispatcher.handle({"type": "voltems/auto/history"})
    sim["auto/review"] = dispatcher.handle({"type": "voltems/auto/review"})

    problems = {
        command: found
        for command in real
        if (found := mismatches(real[command], sim[command], command))
    }
    problems_subscribe = mismatches(real_subscribe, dispatcher.subscribe_payload(), "subscribe")
    assert problems == {}, json.dumps(problems, indent=1)
    assert problems_subscribe == [], problems_subscribe
