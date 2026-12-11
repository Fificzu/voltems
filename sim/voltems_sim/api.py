"""JSON entry point for the page: the Web Worker calls these through Pyodide (D-148).

Everything crosses the boundary as JSON text, so the page never touches Python objects:

    sim = Simulator()
    sim.configure('{"house": "family_ev"}', '{"rce": {...}, "meteo": {...}}', "2026-12-09T12:30Z")
    sim.handle('{"type": "voltems/auto/get"}')  # {"ok": true, "result": {...}}
    sim.subscribe()                              # the voltems/subscribe snapshot
"""

from __future__ import annotations

from datetime import date, datetime
import json
from typing import Any

from .config import ConfigError, SimConfig
from .dispatch import Dispatcher, SimError, Unhandled
from .engine import Engine, SimData


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class Simulator:
    """One simulated installation for one page."""

    def __init__(self) -> None:
        self._dispatcher: Dispatcher | None = None
        self._data = ""  # the last data text: the same again (every minute) changes nothing

    def configure(
        self,
        config: str,
        data: str | None = None,
        now: str | None = None,
        today: str | None = None,
    ) -> str:
        """Apply the bar (and new data or time); returns the validated bar or a field error.

        ``now`` is the simulated moment (the visitor may move it), ``today`` the real date the
        week is lived up to (default: the date of ``now``); the same data text again changes
        nothing, so the minute tick only moves the clock.
        """
        try:
            parsed = SimConfig.from_dict(json.loads(config or "{}"))
            fresh = data if data and data != self._data else None
            sim_data = SimData.from_dict(json.loads(fresh)) if fresh else None
            moment = datetime.fromisoformat(now) if now else None
            anchor = date.fromisoformat(today) if today else None
            if self._dispatcher is None:
                if sim_data is None or moment is None:
                    return _dump({"ok": False, "field": "data"})
                self._dispatcher = Dispatcher(Engine(parsed, sim_data, moment, anchor=anchor))
            else:
                self._dispatcher.engine.configure(parsed, sim_data, moment, anchor)
        except ConfigError as err:
            return _dump({"ok": False, "field": err.field})
        if fresh:
            self._data = fresh
        return _dump({"ok": True, "config": self._engine().config.to_dict()})

    def _engine(self) -> Engine:
        if self._dispatcher is None:
            msg = "configure() first"
            raise RuntimeError(msg)
        return self._dispatcher.engine

    def handle(self, message: str) -> str:
        """Answer a panel message: ``ok`` with the result, an error code, or ``unhandled``."""
        if self._dispatcher is None:
            return _dump({"ok": False, "code": "not_loaded", "message": "configure() first"})
        try:
            result = self._dispatcher.handle(json.loads(message))
        except Unhandled:
            return _dump({"unhandled": True})
        except SimError as err:
            return _dump({"ok": False, "code": err.code, "message": str(err)})
        return _dump({"ok": True, "result": result})

    def config(self) -> str:
        """Return the current bar (it changes when the panel saves battery or tariff)."""
        if self._dispatcher is None:
            return _dump({"ok": False, "field": "data"})
        return _dump({"ok": True, "config": self._engine().config.to_dict()})

    def subscribe(self) -> str:
        """Return the ``voltems/subscribe`` snapshot of now."""
        if self._dispatcher is None:
            return _dump({"v": 1, "configured": False, "setup": None})
        return _dump(self._dispatcher.subscribe_payload())
