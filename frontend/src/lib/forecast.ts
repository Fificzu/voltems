/** Pure helpers of the Forecast screen (values come computed from the backend). */
import type { ForecastResponse, ForecastRow } from "../types/payload";
import { niceScale, type Scale } from "./prices";

/** Y scale in kWh per hour for band, line, actual bars and consumption. */
export function forecastScale(rows: readonly ForecastRow[]): Scale {
    return niceScale(
        rows.flatMap((r) => [r.pv_p90, r.pv_p50, r.pv_actual, r.load]),
        0.5,
    );
}

/** PV minus expected consumption over the day; null when either is unknown. */
export function dayBalance(summary: ForecastResponse["summary"]): number | null {
    if (summary.pv_p50 === null || summary.load === null || !summary.pv_complete) return null;
    return summary.pv_p50 - summary.load;
}

/** Whether the daylight part of the day is in the forecast at all (for the chart). */
export function hasPv(rows: readonly ForecastRow[]): boolean {
    return rows.some((r) => r.pv_p50 !== null || r.pv_actual !== null);
}
