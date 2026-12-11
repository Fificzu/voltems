"""The simulator package: pure modules only, complete, importable without HA (D-148)."""

from __future__ import annotations

import ast
from pathlib import Path
import subprocess
import sys
import zipfile

import pytest

from sim.pack import INTEGRATION, MODULES, PACKAGE, backend_files, data_files, module_files, pack

# Never importable at module level in the browser: no Home Assistant, no HTTP client.
FORBIDDEN = frozenset({"homeassistant", "aiohttp", "probatio", "voluptuous"})


def _is_type_checking(node: ast.stmt) -> bool:
    return (
        isinstance(node, ast.If)
        and isinstance(node.test, ast.Name)
        and node.test.id == "TYPE_CHECKING"
    )


def _module_level_imports(tree: ast.Module) -> list[ast.Import | ast.ImportFrom]:
    """Imports run on import: top level and inside top-level try/if, never TYPE_CHECKING."""
    found: list[ast.Import | ast.ImportFrom] = []
    pending: list[ast.stmt] = list(tree.body)
    while pending:
        node = pending.pop()
        if isinstance(node, ast.Import | ast.ImportFrom):
            found.append(node)
        elif isinstance(node, ast.If) and not _is_type_checking(node):
            pending.extend([*node.body, *node.orelse])
        elif isinstance(node, ast.Try):
            pending.extend([*node.body, *node.orelse, *node.finalbody])
            for handler in node.handlers:
                pending.extend(handler.body)
    return found


def _resolve(module: str, node: ast.ImportFrom) -> list[str]:
    """Relative import -> candidate module paths (``data/rce``), checked against the list."""
    package = Path(module).parent.parts
    base = package[: len(package) - (node.level - 1)] if node.level > 1 else package
    target = [*base, *(node.module.split(".") if node.module else [])]
    if node.module is None:  # ``from . import x``: x is a module of the package
        return ["/".join([*target, alias.name]) for alias in node.names]
    return ["/".join(target)]


@pytest.mark.parametrize("module", MODULES)
def test_packed_module_imports_only_packed_modules(module: str) -> None:
    tree = ast.parse((INTEGRATION / f"{module}.py").read_text(encoding="utf-8"))
    packed = set(MODULES)
    for node in _module_level_imports(tree):
        if isinstance(node, ast.Import):
            roots = {alias.name.split(".")[0] for alias in node.names}
            assert not roots & FORBIDDEN, f"{module}:{node.lineno} imports {roots & FORBIDDEN}"
        elif node.level == 0:
            root = (node.module or "").split(".")[0]
            assert root not in FORBIDDEN, f"{module}:{node.lineno} imports {root}"
        else:
            for target in _resolve(module, node):
                assert target in packed, f"{module}:{node.lineno} needs {target} (not packed)"


def test_backend_imports_only_packed_modules() -> None:
    packed = {f"custom_components.voltems.{m.replace('/', '.')}" for m in MODULES}
    for path in (p for p in backend_files() if p.suffix == ".py"):
        for node in _module_level_imports(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                if node.module.startswith("custom_components."):
                    assert node.module in packed, f"{path.name}: {node.module} is not packed"
                assert node.module.split(".")[0] not in FORBIDDEN, f"{path.name}: {node.module}"


def test_no_writer_in_the_package() -> None:
    # The simulator must not even contain code that could write to an inverter.
    assert not any(m.startswith("executor/") for m in MODULES)
    assert [m for m in MODULES if m.startswith("audit/")] == ["audit/model"]
    assert all((INTEGRATION / f).is_file() for f in module_files())
    assert {f.name for f in data_files()} >= {"tariffs.json"}


IMPORT_ALL = """
import importlib, sys
for name in {forbidden!r}:
    sys.modules[name] = None  # any import of it raises ImportError
sys.path.insert(0, {root!r})
for module in {modules!r}:
    importlib.import_module("custom_components.voltems." + module.replace("/", "."))
from custom_components.voltems.data.tariffs import load_catalog
from custom_components.voltems.adapter.preset import load_preset, available_presets
assert load_catalog().osd
assert [load_preset(p) for p in available_presets()]
import json
from voltems_sim.api import Simulator
sim = Simulator()
assert json.loads(sim.configure("{{}}", "{{}}", "2026-12-09T12:30:00+01:00"))["ok"]
answer = json.loads(sim.handle('{{"type": "voltems/auto/get"}}'))
assert answer["ok"] and answer["result"]["plan"]["hours"], answer
review = json.loads(sim.handle('{{"type": "voltems/auto/review"}}'))
assert review["ok"] and len(review["result"]["days"]) == 7, review
print("ok")
"""


def test_package_imports_without_home_assistant(tmp_path: Path) -> None:
    archive = tmp_path / "voltems.zip"
    names = pack(archive)
    assert f"{PACKAGE}/__init__.py" in names
    extracted = tmp_path / "site-packages"
    with zipfile.ZipFile(archive) as zf:
        zf.extractall(extracted)
    script = IMPORT_ALL.format(forbidden=sorted(FORBIDDEN), root=str(extracted), modules=MODULES)
    result = subprocess.run(
        [sys.executable, "-I", "-c", script], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr[-2000:]
    assert result.stdout.strip() == "ok"


def test_pack_is_deterministic(tmp_path: Path) -> None:
    first, second = tmp_path / "a.zip", tmp_path / "b.zip"
    pack(first)
    pack(second)
    assert first.read_bytes() == second.read_bytes()
