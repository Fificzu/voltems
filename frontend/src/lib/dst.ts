/** The clock change in hour lists: a local hour that repeats needs its UTC offset to tell apart. */
import { dateFormat } from "./format";

/** UTC offset of `iso` in `timeZone`: "UTC+2", "UTC+1", "UTC" (browser zone if unset). */
export function utcOffset(iso: string, timeZone?: string): string {
    const part = dateFormat({ timeZone, timeZoneName: "shortOffset" }, "en-GB")
        .formatToParts(new Date(iso))
        .find((p) => p.type === "timeZoneName");
    return (part?.value ?? "GMT").replace("GMT", "UTC").replace(/^UTC[+-]0$/, "UTC");
}

/**
 * Offsets of the hours whose local time repeats among `starts` (UTC ISO timestamps): in
 * Europe/Warsaw on 25.10.2026 02:00 comes twice, as "UTC+2" and then "UTC+1". Every other day the
 * map is empty and the lists keep their short labels.
 */
export function repeatedHourOffsets(
    starts: readonly string[],
    timeZone?: string,
): Map<string, string> {
    const local = dateFormat(
        {
            timeZone,
            year: "numeric",
            month: "2-digit",
            day: "2-digit",
            hour: "2-digit",
            minute: "2-digit",
            hourCycle: "h23",
        },
        "en-GB",
    );
    const byLocal = new Map<string, string[]>();
    for (const start of starts) {
        const key = local.format(new Date(start));
        byLocal.set(key, [...(byLocal.get(key) ?? []), start]);
    }
    const offsets = new Map<string, string>();
    for (const group of byLocal.values()) {
        if (group.length < 2) continue;
        for (const start of group) offsets.set(start, utcOffset(start, timeZone));
    }
    return offsets;
}
