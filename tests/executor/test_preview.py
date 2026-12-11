"""Write preview (D-098): the service calls the sink would make, in the writers' order."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import async_mock_service

from custom_components.voltems.executor.guard import HaServiceSink, WriteRequest
from custom_components.voltems.executor.preview import runtime_calls, service_call, tou_calls
from custom_components.voltems.executor.runtime import plan_runtime_writes
from custom_components.voltems.executor.tou_writer import plan_field_writes

from ..fakes.fake_inverter import FakeInverter
from .test_runtime import SELL, current
from .test_tou_writer import BEFORE, CURRENT_PROGRAM


def test_tou_preview_lists_the_exact_service_calls_in_order() -> None:
    inverter = FakeInverter(BEFORE)
    calls = tou_calls(plan_field_writes(BEFORE, CURRENT_PROGRAM, inverter.entities))
    assert [c.order for c in calls] == [1, 2, 3, 4]
    first = calls[0]
    assert first.service == "select.select_option"
    assert first.data == {"entity_id": first.entity_id, "option": first.after}
    assert ":" in first.before  # H:MM, as the add-on shows it
    soc = next(c for c in calls if c.field == "prog2_capacity")
    assert (soc.before, soc.after, soc.service) == ("85", "20", "number.set_value")
    assert soc.data == {"entity_id": "number.deye_prog2_capacity", "value": 20.0}
    charge = next(c for c in calls if c.field == "prog2_charge")
    assert (charge.before, charge.after) == ("Allow Grid", "No Grid or Gen")


def test_runtime_preview_follows_the_safe_order() -> None:
    inverter = FakeInverter(CURRENT_PROGRAM)
    fields = inverter.add_controls()
    writes = plan_runtime_writes(SELL, current(inverter, fields), fields)
    calls = runtime_calls(writes, start=5)
    assert [(c.order, c.field) for c in calls] == [(5, "export_limit_power"), (6, "work_mode")]
    assert calls[0].before == "7500"
    assert calls[0].after == "5000"
    assert calls[1].data == {"entity_id": "select.deye_load_limit", "option": "Allow Export"}


async def test_preview_matches_what_the_ha_sink_calls(hass: HomeAssistant) -> None:
    # The preview must never drift from the sink: same service and data for every domain.
    cases: list[tuple[str, float | str | bool]] = [
        ("number.deye_prog1_capacity", 35.0),
        ("select.deye_prog1_charge", "Allow Grid"),
        ("switch.deye_solar_export", True),
        ("switch.deye_solar_export", False),
    ]
    mocks = {
        s: async_mock_service(hass, *s.split("."))
        for s in ("number.set_value", "select.select_option", "switch.turn_on", "switch.turn_off")
    }
    sink = HaServiceSink(hass)
    for entity_id, value in cases:
        service, data = service_call(entity_id, value)
        await sink.async_write(WriteRequest("f", entity_id, value))
        assert mocks[service][-1].data == data
