/** Preview stand-in for `voltems/stats/get` (E7): deterministic, plausible November data. */
import type { StatsBucket, StatsPeriod, StatsResponse, StatsTotals } from "../src/types/payload";

const DAY_MS = 86_400_000;

function iso(d: Date): string {
    return d.toISOString().slice(0, 10);
}

function utcDate(s: string): Date {
    const [y, m, d] = s.split("-").map(Number);
    return new Date(Date.UTC(y ?? 2026, (m ?? 1) - 1, d ?? 1));
}

function empty(): StatsTotals {
    return {
        sold_kwh: 0,
        sold_pln: 0,
        bought_kwh: 0,
        bought_pln: 0,
        balance_pln: 0,
        pv_kwh: 0,
        load_kwh: 0,
        export_kwh: 0,
        import_kwh: 0,
        charge_kwh: 0,
        discharge_kwh: 0,
        self_consumption: null,
        export_exceeds_pv: false,
        self_sufficiency: null,
        battery_efficiency: null,
        hours: 0,
        missing: 0,
    };
}

function add(a: StatsTotals, b: StatsTotals): StatsTotals {
    const r = { ...a };
    for (const k of Object.keys(r) as (keyof StatsTotals)[]) {
        if (typeof r[k] !== "number") continue;
        (r[k] as number) = (a[k] as number) + (b[k] as number);
    }
    r.balance_pln = r.sold_pln - r.bought_pln;
    r.export_exceeds_pv = r.export_kwh > r.pv_kwh;
    r.self_consumption =
        r.pv_kwh > 0 && !r.export_exceeds_pv ? (r.pv_kwh - r.export_kwh) / r.pv_kwh : null;
    r.self_sufficiency =
        r.load_kwh > 0 ? Math.max(0, (r.load_kwh - r.import_kwh) / r.load_kwh) : null;
    // Mock hours do not balance charge and discharge; a plausible constant instead.
    r.battery_efficiency = r.charge_kwh >= 0.5 ? 0.92 : null;
    return r;
}

/** One hour: evening sale at 17-18, night import, a little PV at noon. */
function hour(day: Date, h: number): StatsTotals {
    const seed = (day.getUTCDate() * 7 + h * 13) % 11;
    const t = empty();
    const pv = h >= 8 && h < 15 ? 1.2 + (seed % 4) * 0.4 : 0;
    const load = 0.6 + (seed % 5) * 0.15;
    t.pv_kwh = pv;
    t.load_kwh = load;
    t.hours = 1;
    if (h === 17 || h === 18) {
        t.sold_kwh = 3 + (seed % 3);
        t.sold_pln = t.sold_kwh * 1.72;
        t.export_kwh = t.sold_kwh;
        t.discharge_kwh = t.sold_kwh + load;
    } else if (h >= 21 || h < 6) {
        t.bought_kwh = load;
        t.import_kwh = load;
        t.bought_pln = t.bought_kwh * 0.5858;
    } else if (pv > load) {
        t.charge_kwh = (pv - load) * 1.1;
    } else {
        t.bought_kwh = (load - pv) * 0.3;
        t.import_kwh = t.bought_kwh;
        t.bought_pln = t.bought_kwh * 1.1937;
        t.discharge_kwh = (load - pv) * 0.7;
    }
    t.balance_pln = t.sold_pln - t.bought_pln;
    return t;
}

function dayTotals(day: Date, today: Date): StatsTotals {
    if (day > today) return empty();
    const last = day.getTime() === today.getTime() ? 21 : 24;
    let t = empty();
    for (let h = 0; h < last; h++) t = add(t, hour(day, h));
    return t;
}

function range(period: StatsPeriod, anchor: Date): [Date, Date] {
    if (period === "day") return [anchor, new Date(anchor.getTime() + DAY_MS)];
    if (period === "week") {
        const first = new Date(anchor.getTime() - ((anchor.getUTCDay() + 6) % 7) * DAY_MS);
        return [first, new Date(first.getTime() + 7 * DAY_MS)];
    }
    if (period === "month") {
        const first = new Date(Date.UTC(anchor.getUTCFullYear(), anchor.getUTCMonth(), 1));
        return [first, new Date(Date.UTC(anchor.getUTCFullYear(), anchor.getUTCMonth() + 1, 1))];
    }
    const first = new Date(Date.UTC(anchor.getUTCFullYear(), 0, 1));
    return [first, new Date(Date.UTC(anchor.getUTCFullYear() + 1, 0, 1))];
}

export function statsResponse(period: StatsPeriod, date?: string): StatsResponse {
    const now = new Date();
    const today = new Date(Date.UTC(now.getFullYear(), now.getMonth(), now.getDate()));
    const anchor = date ? utcDate(date) : today;
    const [first, end] = range(period, anchor);
    const buckets: StatsBucket[] = [];
    if (period === "day") {
        const last = first.getTime() === today.getTime() ? 21 : 24;
        for (let h = 0; h < 24; h++) {
            const start = new Date(first.getTime() + (h - 1) * 3_600_000).toISOString();
            buckets.push({ start, ...(h < last ? hour(first, h) : empty()) });
        }
    } else if (period === "year") {
        for (let m = 0; m < 12; m++) {
            const month = new Date(Date.UTC(first.getUTCFullYear(), m, 1));
            const next = new Date(Date.UTC(first.getUTCFullYear(), m + 1, 1));
            let t = empty();
            for (let d = month; d < next; d = new Date(d.getTime() + DAY_MS))
                t = add(t, dayTotals(d, today));
            buckets.push({ start: iso(month), ...t });
        }
    } else {
        for (let d = first; d < end; d = new Date(d.getTime() + DAY_MS)) {
            buckets.push({ start: iso(d), ...dayTotals(d, today) });
        }
    }
    const totals = buckets.reduce<StatsTotals>((a, b) => add(a, b), empty());
    if (period === "day" || period === "week") totals.battery_efficiency = null;
    const prevAnchor = new Date(first.getTime() - DAY_MS);
    return {
        period,
        first: iso(first),
        end: iso(end),
        prev: iso(range(period, prevAnchor)[0]),
        next: end <= today ? iso(end) : null,
        revision: 1,
        totals,
        buckets,
        backfilled: first < new Date(Date.UTC(2026, 10, 1)),
        backfill: { running: false, done: 309, total: 309, first: "2026-01-01" },
    };
}
