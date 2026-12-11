/**
 * Pure helpers of the Prices screen: hour labels in HA's time zone, extremes, chart scale.
 * Prices are computed by the backend only (05-data-sources.md); nothing is recalculated here.
 */
import type { PriceRow } from "../types/payload";
import { MISSING } from "./format";

const HOUR_MS = 3_600_000;

const isNumber = (v: number | null | undefined): v is number =>
    typeof v === "number" && Number.isFinite(v);

/** Local hour (0-23) of an ISO timestamp in `timeZone` (HA's zone; browser zone if unset). */
export function hourOf(iso: string, timeZone?: string): number {
    const parts = new Intl.DateTimeFormat("en-GB", {
        hour: "2-digit",
        hourCycle: "h23",
        timeZone,
    }).formatToParts(new Date(iso));
    return Number(parts.find((p) => p.type === "hour")?.value ?? "0");
}

/** "07:00" style label of the hour start. */
export function hourLabel(iso: string, timeZone?: string): string {
    return `${String(hourOf(iso, timeZone)).padStart(2, "0")}:00`;
}

/** "07:00-08:00" (handles 23:00-00:00). */
export function hourRange(iso: string, timeZone?: string): string {
    const end = new Date(new Date(iso).getTime() + HOUR_MS).toISOString();
    return `${hourLabel(iso, timeZone)}-${hourLabel(end, timeZone)}`;
}

/**
 * Hours given by ascending row indexes, merged into ranges like "00:00-06:00, 21:00-00:00".
 * Rows are consecutive hours, so consecutive indexes are consecutive hours.
 */
export function hourRanges(
    rows: readonly { start: string }[],
    indexes: readonly number[],
    timeZone?: string,
): string[] {
    const out: string[] = [];
    let first = -1;
    let prev = -2;
    const flush = () => {
        const a = rows[first];
        const b = rows[prev];
        if (first >= 0 && a && b)
            out.push(
                `${hourLabel(a.start, timeZone)}-${hourRange(b.start, timeZone).split("-")[1]}`,
            );
    };
    for (const i of indexes) {
        if (i !== prev + 1) {
            flush();
            first = i;
        }
        prev = i;
    }
    flush();
    return out;
}

/** Index of the hourly row containing `now`, or -1. */
export function currentIndex(rows: readonly { start: string }[], now: Date): number {
    const t = now.getTime();
    return rows.findIndex((r) => {
        const start = new Date(r.start).getTime();
        return start <= t && t < start + HOUR_MS;
    });
}

/** Price with fixed decimals, no unit ("1,19"); "—" when unknown. */
export function formatPln(value: number | null | undefined, locale?: string, digits = 2): string {
    if (!isNumber(value)) return MISSING;
    return new Intl.NumberFormat(locale, {
        minimumFractionDigits: digits,
        maximumFractionDigits: digits,
    }).format(value);
}

/** "1,19 zł/kWh"; "—" when unknown. */
export function formatPrice(value: number | null | undefined, locale?: string, digits = 2): string {
    return isNumber(value) ? `${formatPln(value, locale, digits)} zł/kWh` : MISSING;
}

export interface Extreme {
    index: number;
    value: number;
}

type PriceKey = "buy_final_pln_kwh" | "sell_final_pln_kwh";

function pick(rows: readonly PriceRow[], key: PriceKey, better: (a: number, b: number) => boolean) {
    let best: Extreme | null = null;
    rows.forEach((row, index) => {
        const value = row[key];
        if (isNumber(value) && (best === null || better(value, best.value))) {
            best = { index, value };
        }
    });
    return best as Extreme | null;
}

export interface DayStats {
    sellMax: Extreme | null;
    sellMin: Extreme | null;
    sellAvg: number | null;
    buyMin: Extreme | null;
    buyMax: Extreme | null;
}

/** Extremes and mean of a day; the earliest hour wins ties. */
export function dayStats(rows: readonly PriceRow[]): DayStats {
    const sells = rows.map((r) => r.sell_final_pln_kwh).filter(isNumber);
    return {
        sellMax: pick(rows, "sell_final_pln_kwh", (a, b) => a > b),
        sellMin: pick(rows, "sell_final_pln_kwh", (a, b) => a < b),
        sellAvg: sells.length ? sells.reduce((a, b) => a + b, 0) / sells.length : null,
        buyMin: pick(rows, "buy_final_pln_kwh", (a, b) => a < b),
        buyMax: pick(rows, "buy_final_pln_kwh", (a, b) => a > b),
    };
}

/** Zone with the lowest BUY price of the day (shaded in the chart); null for one-zone tariffs. */
export function cheapZone(rows: readonly PriceRow[]): string | null {
    const byZone = new Map<string, number>();
    for (const r of rows) {
        if (r.zone && isNumber(r.buy_final_pln_kwh)) {
            const prev = byZone.get(r.zone);
            byZone.set(
                r.zone,
                prev === undefined ? r.buy_final_pln_kwh : Math.min(prev, r.buy_final_pln_kwh),
            );
        }
    }
    if (byZone.size < 2) return null;
    return [...byZone.entries()].sort((a, b) => a[1] - b[1])[0]?.[0] ?? null;
}

export interface Scale {
    min: number;
    max: number;
    ticks: number[];
}

/** Y scale for BUY and SELL together: always includes 0, steps of 0.25/0.5/1 zł. */
export function priceScale(rows: readonly PriceRow[], targetTicks = 4): Scale {
    return niceScale(
        rows.flatMap((r) => [r.buy_final_pln_kwh, r.sell_final_pln_kwh]),
        0.5,
        targetTicks,
    );
}

/** Scale including 0 and at least `minTop`, with round steps (0.1/0.25/0.5/1/2/5). */
export function niceScale(
    raw: readonly (number | null | undefined)[],
    minTop: number,
    targetTicks = 4,
): Scale {
    const values = raw.filter(isNumber);
    const lo = Math.min(0, ...values);
    const hi = Math.max(minTop, ...values);
    const rawStep = (hi - lo) / targetTicks;
    const step = [0.1, 0.25, 0.5, 1, 2, 5].find((s) => s >= rawStep) ?? 10;
    const min = Math.floor(lo / step) * step;
    const max = Math.ceil(hi / step) * step;
    const ticks: number[] = [];
    for (let v = min; v <= max + 1e-9; v += step) ticks.push(Math.round(v * 1000) / 1000);
    return { min, max, ticks };
}

/** 0..1 position of `value` between the day's min and max sell (for the colour scale). */
export function level(value: number | null | undefined, min: number, max: number): number | null {
    if (!isNumber(value)) return null;
    if (max <= min) return 0.5;
    return Math.min(1, Math.max(0, (value - min) / (max - min)));
}
