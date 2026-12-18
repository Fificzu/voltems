"""Architecture rules enforced by static analysis of the integration source.

Golden rule: every physical write to the inverter goes through ``executor/guard.py``.
Outside of it, no code may call HA services on the ``number``, ``select``, ``switch`` or
``time`` domains (D-158), and no code may call a service with a domain that cannot be verified
statically.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

import pytest

from .conftest import INTEGRATION_DIR

GUARD_MODULE = INTEGRATION_DIR / "executor" / "guard.py"
WRITE_DOMAINS = frozenset({"number", "select", "switch", "time"})


@dataclass(frozen=True, slots=True)
class Violation:
    """A forbidden service call."""

    line: int
    reason: str


def _is_service_call(node: ast.Call) -> bool:
    func = node.func
    if not isinstance(func, ast.Attribute):
        return False
    if func.attr == "async_call":
        return True
    # Sync `hass.services.call(...)`; plain `.call` elsewhere is too generic to flag.
    return (
        func.attr == "call"
        and isinstance(func.value, ast.Attribute)
        and (func.value.attr == "services")
    )


def _domain_arg(node: ast.Call) -> ast.expr | None:
    if node.args:
        return node.args[0]
    return next((kw.value for kw in node.keywords if kw.arg == "domain"), None)


def find_violations(source: str) -> list[Violation]:
    """Return forbidden service calls in ``source``."""
    violations: list[Violation] = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call) or not _is_service_call(node):
            continue
        domain = _domain_arg(node)
        if domain is None:
            continue  # e.g. Debouncer.async_call(): a service call always names its domain
        if not (isinstance(domain, ast.Constant) and isinstance(domain.value, str)):
            violations.append(Violation(node.lineno, "service domain is not a string literal"))
        elif domain.value in WRITE_DOMAINS:
            violations.append(Violation(node.lineno, f"write service on '{domain.value}'"))
    return violations


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ('await hass.services.async_call("number", "set_value", {})', 1),
        ('await hass.services.async_call(domain="select", service="select_option")', 1),
        ('hass.services.call("switch", "turn_on")', 1),
        ("await hass.services.async_call(NUMBER_DOMAIN, SERVICE_SET_VALUE)", 1),
        ('await hass.services.async_call("notify", "mobile_app_pixel", {})', 0),
        ('await hass.services.async_call("persistent_notification", "create", {})', 0),
        ("result = mock.call(1)", 0),
        ("await self._debouncer.async_call()", 0),
    ],
)
def test_detector(source: str, expected: int) -> None:
    assert len(find_violations(source)) == expected


def test_no_inverter_writes_outside_guard() -> None:
    offenders: list[str] = []
    for path in sorted(INTEGRATION_DIR.rglob("*.py")):
        if path == GUARD_MODULE:
            continue
        rel = path.relative_to(INTEGRATION_DIR.parent.parent)
        offenders.extend(
            f"{rel}:{v.line}: {v.reason}" for v in find_violations(path.read_text("utf-8"))
        )
    assert not offenders, "Service calls outside executor/guard.py:\n" + "\n".join(offenders)


def test_guard_path_is_where_docs_say() -> None:
    # Keeps the exemption honest if the module is ever moved/renamed.
    assert GUARD_MODULE.relative_to(INTEGRATION_DIR) == Path("executor/guard.py")


def test_guard_calls_services_only_in_the_ha_sink() -> None:
    # D-094: the HA sink exists (E4b prepared), and it is the only place with service calls.
    tree = ast.parse(GUARD_MODULE.read_text("utf-8"))
    sink = next(
        n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == "HaServiceSink"
    )
    inside = {id(n) for n in ast.walk(sink)}
    stray = [
        n.lineno
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and _is_service_call(n) and id(n) not in inside
    ]
    assert not stray, f"service calls in guard.py outside HaServiceSink: lines {stray}"
    calls = [n for n in ast.walk(sink) if isinstance(n, ast.Call) and _is_service_call(n)]
    domains = {d.value for n in calls if isinstance(d := _domain_arg(n), ast.Constant)}
    assert domains == WRITE_DOMAINS  # literal domains: number, select, switch, time


def test_writes_unlocked_since_e4b() -> None:
    # Unlocked on 15.11.2026 (D-094, D-112).
    # Locking again is a deliberate change of WRITES_UNLOCKED and of this test together.
    from custom_components.voltems.executor import guard  # noqa: PLC0415

    assert guard.WRITES_UNLOCKED is True
    assert isinstance(guard.production_sink(None), guard.HaServiceSink)  # type: ignore[arg-type]
