/** Battery helpers (pure). Sign convention (D-026): power > 0 discharge, < 0 charge. */

export type BatteryActivity = "charging" | "discharging" | "idle";

export const IDLE_THRESHOLD_W = 50;
/** Longer estimates are not meaningful (and fluctuate wildly at low power). */
export const MAX_ESTIMATE_MIN = 48 * 60;

export function batteryActivity(powerW: number): BatteryActivity {
    if (powerW <= -IDLE_THRESHOLD_W) return "charging";
    if (powerW >= IDLE_THRESHOLD_W) return "discharging";
    return "idle";
}

export interface BatteryEstimate {
    kind: "to_full" | "to_reserve";
    minutes: number;
}

/** Time until full (charging) or until the reserve SOC (discharging); null when not meaningful. */
export function batteryEstimate(
    socPct: number,
    powerW: number,
    capacityKwh: number,
    reservePct: number,
): BatteryEstimate | null {
    const activity = batteryActivity(powerW);
    if (activity === "idle" || capacityKwh <= 0) return null;
    const powerKw = Math.abs(powerW) / 1000;
    const remainingPct = activity === "charging" ? 100 - socPct : socPct - reservePct;
    if (remainingPct <= 0) return null;
    const minutes = Math.round(((capacityKwh * remainingPct) / 100 / powerKw) * 60);
    if (minutes > MAX_ESTIMATE_MIN) return null;
    return { kind: activity === "charging" ? "to_full" : "to_reserve", minutes };
}

/** Split minutes into hours and minutes for the i18n template. */
export function hoursMinutes(minutes: number): { h: number; m: number } {
    return { h: Math.floor(minutes / 60), m: minutes % 60 };
}
