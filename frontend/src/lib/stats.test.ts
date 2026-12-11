import { describe, expect, it } from "vitest";
import type { StatsBucket } from "../types/payload";
import { axisLabel, drillDown, niceStep, periodTitle, rowLabel, statsScale } from "./stats";

const ZERO = {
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
    hours: 1,
    missing: 0,
};

const bucket = (start: string, sold = 0, bought = 0): StatsBucket => ({
    ...ZERO,
    start,
    sold_pln: sold,
    bought_pln: bought,
});

describe("stats helpers (D-079)", () => {
    it("picks round steps at any magnitude", () => {
        expect(niceStep(0.3)).toBe(0.5);
        expect(niceStep(4)).toBe(5);
        expect(niceStep(180)).toBe(200);
        expect(niceStep(2200)).toBe(2500);
    });

    it("scales sold up and bought down around zero", () => {
        const scale = statsScale(
            [bucket("2026-11-01", 730, 0), bucket("2026-11-02", 0, 240)],
            "pln",
        );
        expect(scale.max).toBeGreaterThanOrEqual(730);
        expect(scale.min).toBeLessThanOrEqual(-240);
        expect(scale.ticks).toContain(0);
        expect(statsScale([bucket("2026-11-01")], "pln")).toEqual({
            min: 0,
            max: 0.25,
            ticks: [0, 0.25],
        });
    });

    it("labels buckets per period in HA's time zone", () => {
        const hour = bucket("2026-11-06T16:00:00+00:00");
        expect(axisLabel(hour, "day", "Europe/Warsaw")).toBe("17");
        expect(rowLabel(hour, "day", "Europe/Warsaw")).toBe("17:00-18:00");
        expect(axisLabel(bucket("2026-11-02"), "week")).toBe("pon.");
        expect(axisLabel(bucket("2026-11-02"), "month")).toBe("2");
        expect(rowLabel(bucket("2026-11-01"), "year")).toBe("listopad");
    });

    it("titles the range", () => {
        expect(periodTitle("week", "2026-11-02", "2026-11-09")).toBe("2-8 lis 2026");
        expect(periodTitle("week", "2026-10-26", "2026-11-02")).toBe("26 paź-1 lis 2026");
        expect(periodTitle("month", "2026-11-01", "2026-12-01")).toBe("listopad 2026");
        expect(periodTitle("year", "2026-01-01", "2027-01-01")).toBe("2026");
    });

    it("drills down from year to month to day", () => {
        expect(drillDown("year")).toBe("month");
        expect(drillDown("week")).toBe("day");
        expect(drillDown("day")).toBeNull();
    });
});
