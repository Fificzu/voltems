/**
 * Pure helpers of the Statistics screen (E7, D-079): bar values, chart scale, labels.
 * Money and energy are settled by the backend; nothing is recalculated here.
 */
import { uiLocale } from "../i18n/i18n";
import type { StatsBucket, StatsPeriod, StatsTotals } from "../types/payload";
import { dateFormat } from "./format";
import { hourOf } from "./prices";

export type StatsUnit = "pln" | "kwh";

/** Sold value of a range in the chosen unit (bars above zero). */
export function soldValue(t: StatsTotals, unit: StatsUnit): number {
    return unit === "pln" ? t.sold_pln : t.sold_kwh;
}

/** Bought value of a range in the chosen unit (bars below zero, returned positive). */
export function boughtValue(t: StatsTotals, unit: StatsUnit): number {
    return unit === "pln" ? t.bought_pln : t.bought_kwh;
}

export interface StatsScale {
    min: number;
    max: number;
    ticks: number[];
}

/** Round step 1/2/2.5/5 x 10^n. */
export function niceStep(raw: number): number {
    if (!(raw > 0)) return 1;
    const power = 10 ** Math.floor(Math.log10(raw));
    const step = [1, 2, 2.5, 5, 10].find((m) => m * power >= raw - 1e-12) ?? 10;
    return step * power;
}

/** Scale from -max(bought) to max(sold), always including 0, with round ticks. */
export function statsScale(
    buckets: readonly StatsTotals[],
    unit: StatsUnit,
    targetTicks = 4,
): StatsScale {
    const hi = Math.max(0, ...buckets.map((b) => soldValue(b, unit)));
    const lo = -Math.max(0, ...buckets.map((b) => boughtValue(b, unit)));
    const span = hi - lo || 1;
    const step = niceStep(span / targetTicks);
    const max = Math.max(step, Math.ceil(hi / step) * step);
    const min = lo < 0 ? Math.floor(lo / step) * step : 0;
    const ticks: number[] = [];
    for (let v = min; v <= max + step / 1000; v += step) ticks.push(Math.round(v * 1e6) / 1e6);
    return { min, max, ticks };
}

/** Local calendar date of a "YYYY-MM-DD" bucket, as a UTC midnight Date (format with UTC). */
export function dateOf(iso: string): Date {
    const [y, m, d] = iso.split("-").map(Number);
    return new Date(Date.UTC(y ?? 1970, (m ?? 1) - 1, d ?? 1));
}

/** Dates in the UI language, never in HA's (D-143). */
function fmt(date: Date, options: Intl.DateTimeFormatOptions): string {
    return dateFormat({ timeZone: "UTC", ...options }).format(date);
}

/** Short axis label of a bucket: hour "07", weekday "pn", day "6", month "lis". */
export function axisLabel(bucket: StatsBucket, period: StatsPeriod, timeZone?: string): string {
    switch (period) {
        case "day":
            return String(hourOf(bucket.start, timeZone)).padStart(2, "0");
        case "week":
            return fmt(dateOf(bucket.start), { weekday: "short" });
        case "month":
            return String(dateOf(bucket.start).getUTCDate());
        case "year":
            return fmt(dateOf(bucket.start), { month: "short" });
    }
}

/** Row label of a bucket: "07:00-08:00", "pn 03.11", "listopad". */
export function rowLabel(bucket: StatsBucket, period: StatsPeriod, timeZone?: string): string {
    if (period === "day") {
        const hour = hourOf(bucket.start, timeZone);
        const next = (hour + 1) % 24;
        return `${String(hour).padStart(2, "0")}:00-${String(next).padStart(2, "0")}:00`;
    }
    const date = dateOf(bucket.start);
    if (period === "year") return fmt(date, { month: "long" });
    return fmt(date, { weekday: "short", day: "2-digit", month: "2-digit" });
}

/** Title of the shown range: "pt, 6 lis 2026", "3-9 lis 2026", "listopad 2026", "2026". */
export function periodTitle(period: StatsPeriod, first: string, end: string): string {
    const start = dateOf(first);
    switch (period) {
        case "day":
            return fmt(start, {
                weekday: "short",
                day: "numeric",
                month: "short",
                year: "numeric",
            });
        case "week": {
            const last = new Date(dateOf(end).getTime() - 86_400_000);
            const sameMonth = last.getUTCMonth() === start.getUTCMonth();
            const from = fmt(
                start,
                sameMonth ? { day: "numeric" } : { day: "numeric", month: "short" },
            );
            const to = fmt(last, { day: "numeric", month: "short", year: "numeric" });
            return `${from}-${to}`;
        }
        case "month":
            return fmt(start, { month: "long", year: "numeric" });
        case "year":
            return String(start.getUTCFullYear());
    }
}

/** Which period a tapped bucket drills down to (day view has no finer level). */
export function drillDown(period: StatsPeriod): StatsPeriod | null {
    return period === "year" ? "month" : period === "day" ? null : "day";
}
