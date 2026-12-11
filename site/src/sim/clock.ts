/**
 * The simulator's clock (D-148): live, or moved by the visitor over today and tomorrow in steps of
 * half an hour, stepped or played. Steps count from today's local midnight in Warsaw. The model
 * is hourly (power steady within an hour, SOC linear), so half an hour is the finest useful step.
 */

export const STEP_MIN = 30;
/** Today and tomorrow in steps. */
export const STEPS = (48 * 60) / STEP_MIN;
const STEP_MS = STEP_MIN * 60_000;
const HOUR_MS = 3_600_000;

/** UTC instant of local midnight (Europe/Warsaw) of the day containing ``moment``. */
export function warsawMidnight(moment: Date): Date {
    const fmt = new Intl.DateTimeFormat("en-GB", {
        timeZone: "Europe/Warsaw",
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        hourCycle: "h23",
    });
    const part = (d: Date, type: string) =>
        fmt.formatToParts(d).find((p) => p.type === type)?.value ?? "";
    const day = `${part(moment, "year")}-${part(moment, "month")}-${part(moment, "day")}`;
    const base = Date.parse(`${day}T00:00:00Z`);
    for (const offset of [-1, -2, 0]) {
        const candidate = new Date(base + offset * HOUR_MS);
        const sameDay =
            `${part(candidate, "year")}-${part(candidate, "month")}-${part(candidate, "day")}` ===
            day;
        if (sameDay && part(candidate, "hour") === "00") return candidate;
    }
    return new Date(base);
}

/** Step index (0 = today 0:00 .. 95 = tomorrow 23:30) of ``moment``. */
export function stepIndex(moment: Date, midnight: Date): number {
    const index = Math.floor((moment.getTime() - midnight.getTime()) / STEP_MS);
    return Math.min(STEPS - 1, Math.max(0, index));
}

/** The simulated moment of a step: exactly that time (23:00, 23:30, ...). */
export function momentOf(index: number, midnight: Date): Date {
    return new Date(midnight.getTime() + index * STEP_MS);
}

/** Day, hour and minute labels in Polish for the clock output. */
export function clockParts(moment: Date): { day: string; hour: string; minute: string } {
    const day = new Intl.DateTimeFormat("pl-PL", {
        timeZone: "Europe/Warsaw",
        weekday: "short",
        day: "numeric",
        month: "short",
    }).format(moment);
    const hour = new Intl.DateTimeFormat("pl-PL", {
        timeZone: "Europe/Warsaw",
        hour: "2-digit",
        hourCycle: "h23",
    }).format(moment);
    const minute = String(new Date(moment).getUTCMinutes()).padStart(2, "0");
    return { day, hour, minute };
}
