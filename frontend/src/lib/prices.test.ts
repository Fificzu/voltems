import { describe, expect, it } from "vitest";
import type { PriceRow } from "../types/payload";
import { formatPrice } from "./format";
import {
    cheapZone,
    currentIndex,
    dayStats,
    hourLabel,
    hourOf,
    hourRange,
    hourRanges,
    level,
    priceScale,
} from "./prices";

const TZ = "Europe/Warsaw";

function row(start: string, zone: string, buy: number | null, sell: number | null): PriceRow {
    return {
        start,
        zone,
        buy_source: buy === null ? null : "catalog",
        buy_components: [],
        buy_net_pln_kwh: buy === null ? null : buy / 1.23,
        buy_final_pln_kwh: buy,
        sell_source: sell === null ? null : "rce",
        rce_pln_kwh: sell === null ? null : sell / 1.23,
        sell_final_pln_kwh: sell,
        estimated: false,
        complete: buy !== null && sell !== null,
    };
}

const rows = [
    row("2026-11-04T23:00:00+00:00", "offpeak", 0.5858, 1.126), // 00:00 local
    row("2026-11-05T05:00:00+00:00", "peak", 1.1937, 1.685), // 06:00
    row("2026-11-05T13:00:00+00:00", "peak", 1.1937, 2.105), // 14:00
    row("2026-11-05T21:00:00+00:00", "offpeak", 0.5858, -0.05), // 22:00
];

describe("hours in HA's time zone", () => {
    it("labels the local hour", () => {
        expect(hourOf("2026-11-04T23:00:00+00:00", TZ)).toBe(0);
        expect(hourLabel("2026-11-05T13:00:00+00:00", TZ)).toBe("14:00");
        expect(hourRange("2026-11-05T22:00:00+00:00", TZ)).toBe("23:00-00:00");
    });

    it("handles the extra autumn DST hour", () => {
        // 25.10.2026: 02:00 local happens twice.
        expect(hourLabel("2026-10-25T00:00:00+00:00", TZ)).toBe("02:00");
        expect(hourLabel("2026-10-25T01:00:00+00:00", TZ)).toBe("02:00");
    });

    it("finds the current row", () => {
        expect(currentIndex(rows, new Date("2026-11-05T13:30:00Z"))).toBe(2);
        expect(currentIndex(rows, new Date("2026-11-05T12:30:00Z"))).toBe(-1);
    });
});

describe("day statistics", () => {
    it("finds extremes and the mean", () => {
        const s = dayStats(rows);
        expect(s.sellMax).toEqual({ index: 2, value: 2.105 });
        expect(s.sellMin).toEqual({ index: 3, value: -0.05 });
        expect(s.buyMin).toEqual({ index: 0, value: 0.5858 });
        expect(s.buyMax).toEqual({ index: 1, value: 1.1937 });
        expect(s.sellAvg).toBeCloseTo((1.126 + 1.685 + 2.105 - 0.05) / 4);
    });

    it("ignores unknown values", () => {
        const s = dayStats([row("2026-11-05T13:00:00+00:00", "peak", 1.1937, null)]);
        expect(s.sellMax).toBeNull();
        expect(s.sellAvg).toBeNull();
    });

    it("finds the cheap zone only for multi-zone tariffs", () => {
        expect(cheapZone(rows)).toBe("offpeak");
        expect(cheapZone([row("2026-11-05T13:00:00+00:00", "all", 0.9, 1)])).toBeNull();
    });
});

describe("chart scale", () => {
    it("includes zero and negative prices", () => {
        const s = priceScale(rows);
        expect(s.min).toBeLessThan(0);
        expect(s.max).toBeGreaterThanOrEqual(2.105);
        expect(s.ticks).toContain(0);
    });

    it("has a sane range without data", () => {
        expect(priceScale([])).toEqual({ min: 0, max: 0.5, ticks: [0, 0.25, 0.5] });
    });

    it("maps levels to 0..1", () => {
        expect(level(1, 0, 2)).toBe(0.5);
        expect(level(5, 0, 2)).toBe(1);
        expect(level(null, 0, 2)).toBeNull();
        expect(level(1, 1, 1)).toBe(0.5);
    });
});

describe("formatting", () => {
    it("formats prices in the locale with a dash for unknown", () => {
        expect(formatPrice(1.193715, "pl")).toBe("1,19 zł/kWh");
        expect(formatPrice(null, "pl")).toBe("—");
    });
});

describe("hour ranges", () => {
    // 24 consecutive hours of 17.11 local time (UTC+1).
    const day = Array.from({ length: 24 }, (_, h) => ({
        start: new Date(Date.UTC(2026, 10, 16, 23 + h)).toISOString(),
    }));

    it("merges consecutive hours and ends a range at the next hour", () => {
        expect(hourRanges(day, [0, 1, 2, 3, 4, 5, 21, 22, 23], TZ)).toEqual([
            "00:00-06:00",
            "21:00-00:00",
        ]);
    });

    it("keeps single hours apart", () => {
        expect(hourRanges(day, [3, 5], TZ)).toEqual(["03:00-04:00", "05:00-06:00"]);
    });

    it("is empty without hours", () => {
        expect(hourRanges(day, [], TZ)).toEqual([]);
    });
});
