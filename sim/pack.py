"""Pack the integration's pure modules for Pyodide (D-148).

The browser gets ``custom_components.voltems`` with an empty ``__init__.py`` (the real one imports
Home Assistant) and only the modules below, so the simulator backend imports them exactly as the
tests do. Relative imports between them keep working. Stdlib only, so
the Docker build can run it with a bare Python: ``python3 sim/pack.py out/voltems.zip``.

Never add the executor here: the simulator has no way to write to an inverter. From ``audit``
only the pure event model (the review reads plan adoptions from it), never the log.
"""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Final
import zipfile

INTEGRATION: Final = Path(__file__).resolve().parent.parent / "custom_components" / "voltems"
PACKAGE: Final = "custom_components/voltems"

# Paths relative to the integration, without ``.py``. Sub-package ``__init__`` files are added.
MODULES: Final = (
    "auto_plan",
    "const",
    "payloads",
    "plan_compare",
    "plan_review",
    "schedule_view",
    "setup_logic",
    "adapter/capabilities",
    "adapter/codec",
    "adapter/fields",
    "adapter/mapping",
    "adapter/preset",
    "adapter/tou",
    "audit/model",
    "data/calendar",
    "data/consumption",
    "data/consumption_rhythm",
    "data/consumption_temp",
    "data/dynamic_price",
    "data/forecast_model",
    "data/heating",
    "data/money",
    "data/open_meteo",
    "data/prices",
    "data/rce",
    "data/solcast",
    "data/statistics_rows",
    "data/tariff_form",
    "data/tariffs",
    "planner/auto",
    "planner/auto_settings",
    "planner/compiler",
    "planner/deposit",
    "planner/dp",
    "planner/estimate",
    "planner/full_charge",
    "planner/inputs",
    "planner/instruction",
    "planner/model",
    "planner/power",
    "planner/sell_floor",
    "planner/settings",
    "planner/simulate",
    "planner/slot",
    "planner/strategies",
    "stats/model",
)
DATA_GLOBS: Final = ("adapter/presets/*.json", "data/catalog/*.json")
# The simulator backend (sim/voltems_sim), packed next to the integration's modules.
BACKEND: Final = Path(__file__).resolve().parent / "voltems_sim"
BACKEND_PACKAGE: Final = "voltems_sim"
# Fixed timestamp: the same sources give the same bytes (cacheable, comparable).
ZIP_TIME: Final = (2026, 1, 1, 0, 0, 0)


def module_files(root: Path = INTEGRATION) -> list[Path]:
    """Python files of the package (relative to ``root``), sub-package ``__init__`` included."""
    files = {Path(f"{m}.py") for m in MODULES}
    files |= {Path(m).parent / "__init__.py" for m in MODULES if "/" in m}
    missing = sorted(str(f) for f in files if not (root / f).is_file())
    if missing:
        msg = f"missing modules: {missing}"
        raise FileNotFoundError(msg)
    return sorted(files)


def data_files(root: Path = INTEGRATION) -> list[Path]:
    """Return the data files the packed modules read (presets, tariff catalog)."""
    return sorted(p.relative_to(root) for g in DATA_GLOBS for p in root.glob(g))


def pack(out: Path, root: Path = INTEGRATION) -> list[str]:
    """Write the zip; return its member names."""
    out.parent.mkdir(parents=True, exist_ok=True)
    members: list[str] = []
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:

        def add(name: str, data: bytes) -> None:
            info = zipfile.ZipInfo(name, ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, data)
            members.append(name)

        add(f"{PACKAGE}/__init__.py", b'"""VoltEMS modules for the simulator (D-148)."""\n')
        for rel in [*module_files(root), *data_files(root)]:
            add(f"{PACKAGE}/{rel.as_posix()}", (root / rel).read_bytes())
        for path in backend_files():
            add(f"{BACKEND_PACKAGE}/{path.name}", path.read_bytes())
    return members


def backend_files() -> list[Path]:
    """Files of the simulator backend: its modules and presets."""
    return sorted([*BACKEND.glob("*.py"), *BACKEND.glob("*.json")])


def main(argv: list[str]) -> int:
    """CLI: ``pack.py OUT.zip``."""
    if len(argv) != 2:
        print("usage: pack.py OUT.zip", file=sys.stderr)
        return 2
    names = pack(Path(argv[1]))
    print(f"{argv[1]}: {len(names)} files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
