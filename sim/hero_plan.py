"""Plan shown in the hero of voltems.pl, computed by the real planner (D-148).

Real RCE of 5.11.2026 (test fixture), Enea G12w from the catalog, a 10 kWp roof in November and
an evening-heavy household with a 15 kWh battery. Run after planner changes:

    uv run python -m sim.hero_plan site/src/data/hero-plan.json
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
import json
from pathlib import Path
import sys
from typing import Any, Final
from zoneinfo import ZoneInfo

from custom_components.voltems.data.prices import PricingContext, SellSettings, price_hours
from custom_components.voltems.data.rce import hourly, local_day_bounds, parse_records
from custom_components.voltems.data.tariffs import TariffSelection, load_catalog, resolve
from custom_components.voltems.planner.auto import Plan, PlanHourInput, PlannerSettings, make_plan
from custom_components.voltems.planner.deposit import deposit_value, effective_buy
from custom_components.voltems.planner.strategies import ArbitrageMode, Strategy

ROOT: Final = Path(__file__).resolve().parent.parent
TZ: Final = ZoneInfo("Europe/Warsaw")
DAY: Final = date(2026, 11, 5)
RCE_FIXTURE: Final = ROOT / "tests" / "fixtures" / "rce" / "2026-11-05.json"
TARIFF: Final = TariffSelection(osd="enea", tariff="G12w", seller="enea", product="enea_g12w_2026")
# kWh per local hour: a 10 kWp roof on a clear November day, and the household.
PV: Final = [0.0] * 8 + [0.3, 1.1, 2.0, 2.6, 2.7, 2.2, 1.3, 0.4] + [0.0] * 8
LOAD: Final = (
    [0.5] * 6
    + [1.2, 1.6, 0.9, 0.7, 0.7, 0.8, 0.9, 0.8, 0.9, 1.1]
    + [
        2.0,
        2.4,
        2.3,
        1.9,
        1.4,
        0.9,
        0.6,
        0.5,
    ]
)
SETTINGS: Final = PlannerSettings(
    strategy=Strategy.MAX_PROFIT,
    arbitrage=ArbitrageMode.OFF,
    capacity_kwh=15,
    reserve_soc=20,
    wear_pln_kwh=0.08,
    sell_margin_pln_kwh=0.30,
    min_export_price=0.20,
    min_sell_price=1.10,
    max_charge_kw=6.0,
    max_discharge_kw=6.0,
    max_grid_charge_kw=5.0,
    max_export_kw=6.0,
    soc_min=15,
)
SOC_START: Final = 30.0


def compute() -> dict[str, Any]:
    """Compute the hero plan as JSON for the site."""
    catalog = load_catalog()
    tariff = resolve(catalog, TARIFF)
    ctx = PricingContext(tz=TZ, catalog=catalog, tariff=tariff, sell=SellSettings())
    quarters = parse_records(json.loads(RCE_FIXTURE.read_text(encoding="utf-8"))["value"])
    start, end = local_day_bounds(DAY, TZ)
    rows = price_hours(ctx, hourly(quarters, start, end))
    deposit = deposit_value(DAY, auto=True, manual=1.0)
    horizon: list[PlanHourInput] = []
    for row in rows:
        local = row.start.astimezone(TZ)
        buy = row.buy_final_pln_kwh
        if buy is None:
            msg = f"no BUY price at {local}"
            raise ValueError(msg)
        horizon.append(
            PlanHourInput(
                start=row.start,
                buy=buy,
                sell=row.sell_final_pln_kwh,
                sell_estimated=False,
                pv_p10=PV[local.hour] * 0.6,
                pv_p50=PV[local.hour],
                load=LOAD[local.hour],
                zone=row.zone,
                buy_distribution=row.buy_distribution_pln_kwh,
                deposit_value=deposit,
            )
        )
    next_start, next_end = local_day_bounds(DAY + timedelta(days=1), TZ)
    next_rows = price_hours(ctx, hourly({}, next_start, next_end))
    next_buys: list[float | None] = [
        effective_buy(r.buy_final_pln_kwh, r.buy_distribution_pln_kwh, deposit)
        if r.buy_final_pln_kwh is not None
        else None
        for r in next_rows
    ]
    plan = make_plan(start, SOC_START, horizon, next_buys, SETTINGS, tz=TZ)
    if not isinstance(plan, Plan):
        msg = f"planner refused: {plan}"
        raise TypeError(msg)
    return {
        "day": DAY.isoformat(),
        "battery_kwh": SETTINGS.capacity_kwh,
        "pv_kwp": 10,
        "tariff": "Enea G12w",
        "soc_start": SOC_START,
        "cost_pln": round(plan.cost, 2),
        "hours": [
            {
                "hour": h.start.astimezone(TZ).hour,
                "action": h.action.value,
                "soc_end": round(h.soc_end, 1),
                "buy": round(h.buy, 3),
                "sell": round(h.sell, 3) if h.sell is not None else None,
                "pv": round(h.pv, 2),
                "load": round(h.load, 2),
                "reason": h.reason,
                "reason_params": h.reason_params,
            }
            for h in plan.hours
        ],
        "generated": datetime.now(UTC).date().isoformat(),
    }


def main(argv: list[str]) -> int:
    """CLI: ``hero_plan.py OUT.json``."""
    if len(argv) != 2:
        print("usage: python -m sim.hero_plan OUT.json", file=sys.stderr)
        return 2
    out = Path(argv[1])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(compute(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
