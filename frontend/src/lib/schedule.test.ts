import { describe, expect, it } from "vitest";
import type { HourSetting } from "../types/schedule";
import {
    applyToHours,
    formatHours,
    hourLabel,
    modeKey,
    padTime,
    planActionKey,
    rangeLabel,
    rangeOfHour,
    sameSetting,
    sortedHours,
    spreadChargeCurrent,
    spreadHours,
    spreadStartSoc,
    toggleHours,
    touRows,
} from "./schedule";

const NORMAL: HourSetting = {
    mode: "normal",
    tou_soc: 20,
    charge_current_a: 180,
    discharge_current_a: 180,
    export_limit_w: 7500,
    min_sell_price: 0.2,
    pv_export: "by_price",
    grid_charge: false,
    grid_charge_current_a: 100,
    sell_stop_soc: null,
};

describe("labels and ranges", () => {
    it("formats hours and ranges over midnight", () => {
        expect(hourLabel(6)).toBe("06-07");
        expect(hourLabel(23)).toBe("23-00");
        expect(rangeLabel({ start_hour: 21, end_hour: 30, soc: 100, charge: "grid" })).toBe(
            "21:00-6:00",
        );
    });

    it("finds the range of an hour, also after midnight", () => {
        const ranges = [
            { start_hour: 6, end_hour: 21, soc: 20, charge: "none" as const },
            { start_hour: 21, end_hour: 30, soc: 100, charge: "grid" as const },
        ];
        expect(rangeOfHour(ranges, 3)).toBe(1);
        expect(rangeOfHour(ranges, 22)).toBe(1);
        expect(rangeOfHour(ranges, 6)).toBe(0);
    });
});

describe("draft edits", () => {
    it("replaces only the selected hours with copies", () => {
        const draft = Array.from({ length: 24 }, () => ({ ...NORMAL }));
        const sell = { ...NORMAL, mode: "sell" as const, sell_stop_soc: 50 };
        const next = applyToHours(draft, [17, 18], sell);
        expect(next[17]).toEqual(sell);
        expect(next[17]).not.toBe(sell);
        expect(next[16]).toBe(draft[16]);
        expect(sameSetting(next[18] as HourSetting, sell)).toBe(true);
        expect(sameSetting(NORMAL, sell)).toBe(false);
        expect(sortedHours(new Set([5, 1, 3]))).toEqual([1, 3, 5]);
    });
});

describe("spreadChargeCurrent", () => {
    it("spreads 20 -> 100 % of 30 kWh over 9 h at 51.2 V", () => {
        // 24 kWh / 0.95 / (51.2 V * 9 h) = 54.8 A -> 55 A
        expect(
            spreadChargeCurrent({
                capacityKwh: 30,
                fromSoc: 20,
                targetSoc: 100,
                hours: 9,
                voltageV: 51.2,
            }),
        ).toBe(55);
    });

    it("caps at the maximum and refuses nonsense", () => {
        const base = { capacityKwh: 30, fromSoc: 20, targetSoc: 100, voltageV: 51.2 };
        expect(spreadChargeCurrent({ ...base, hours: 1, maxA: 185 })).toBe(185);
        expect(spreadChargeCurrent({ ...base, hours: 0 })).toBeNull();
        expect(spreadChargeCurrent({ ...base, hours: 3, fromSoc: 100 })).toBeNull();
    });
});

describe("touRows", () => {
    const dem = [
        { start: "0:00", soc: 100, power_w: 8000, charge: "grid" as const },
        { start: "6:00", soc: 20, power_w: 8000, charge: "none" as const },
        { start: "9:00", soc: 20, power_w: 8000, charge: "none" as const },
        { start: "13:00", soc: 20, power_w: 8000, charge: "none" as const },
        { start: "17:00", soc: 20, power_w: 8000, charge: "none" as const },
        { start: "21:00", soc: 100, power_w: 8000, charge: "grid" as const },
    ];

    it("shows each program as a range closed by the next start", () => {
        const rows = touRows(dem);
        expect(rows.map((r) => `${r.from.value}-${r.to.value}`)).toEqual([
            "00:00-06:00",
            "06:00-09:00",
            "09:00-13:00",
            "13:00-17:00",
            "17:00-21:00",
            "21:00-00:00",
        ]);
        expect(rows[0]?.grid.value).toBe(true);
        expect(rows[1]?.grid.value).toBe(false);
        expect(rows.every((r) => r.from.other === undefined)).toBe(true);
    });

    it("moving a start changes the previous program's end too", () => {
        // A real inverter photo: program 6 from 21:15 -> program 5 now ends at 21:15.
        const moved = dem.map((s, i) => (i === 5 ? { ...s, start: "21:15" } : s));
        const rows = touRows(moved, dem);
        expect(rows[4]?.to).toEqual({ value: "21:15", other: "21:00" });
        expect(rows[5]?.from).toEqual({ value: "21:15", other: "21:00" });
        expect(rows[3]?.to.other).toBeUndefined();
        expect(padTime("6:00")).toBe("06:00");
    });
});

describe("spreadStartSoc", () => {
    it("starts from the battery now when the selection includes the current hour", () => {
        expect(
            spreadStartSoc({ hours: [21, 22, 23, 0], nowHour: 21, socNow: 28.4, reserveSoc: 20 }),
        ).toEqual({ soc: 28, source: "now" });
    });

    it("assumes the reserve for a later window or an unknown SOC", () => {
        expect(
            spreadStartSoc({ hours: [22, 23], nowHour: 21, socNow: 28, reserveSoc: 20 }),
        ).toEqual({
            soc: 20,
            source: "reserve",
        });
        expect(spreadStartSoc({ hours: [21], nowHour: 21, socNow: null, reserveSoc: 20 })).toEqual({
            soc: 20,
            source: "reserve",
        });
    });
});

describe("toggleHours", () => {
    it("toggles one hour without Shift", () => {
        expect([...toggleHours(new Set([3]), 5, 3, false)].sort((a, b) => a - b)).toEqual([3, 5]);
        expect([...toggleHours(new Set([3, 5]), 5, 3, false)]).toEqual([3]);
    });

    it("selects the whole run from the last clicked hour with Shift, both directions", () => {
        const run = (sel: number[], hour: number, anchor: number) =>
            [...toggleHours(new Set(sel), hour, anchor, true)].sort((a, b) => a - b);
        expect(run([6], 20, 6)).toEqual([6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20]);
        expect(run([20], 17, 20)).toEqual([17, 18, 19, 20]);
        // Shift on a selected hour clears the run (the clicked hour's new state wins).
        expect(run([6, 7, 8, 9], 7, 9)).toEqual([6]);
    });

    it("without an anchor Shift is a plain toggle", () => {
        expect([...toggleHours(new Set(), 4, undefined, true)]).toEqual([4]);
    });
});

describe("spreadHours", () => {
    const at = new Date("2026-11-15T20:51:00Z"); // 21:51 in Warsaw
    it("counts only the rest of the current hour when it is selected", () => {
        const night = [21, 22, 23, 0, 1, 2, 3, 4, 5];
        expect(spreadHours(night, at, "Europe/Warsaw")).toBeCloseTo(8.15, 2);
        expect(formatHours(spreadHours(night, at, "Europe/Warsaw"), "pl")).toBe("8,2");
    });

    it("counts whole hours for a later window", () => {
        expect(spreadHours([22, 23], at, "Europe/Warsaw")).toBe(2);
        expect(formatHours(2, "pl")).toBe("2");
    });
});

describe("PV export label (D-136)", () => {
    const sell: HourSetting = { ...NORMAL, mode: "sell" };

    it("a Sell hour starting at the slot SOC only exports PV", () => {
        expect(modeKey(sell, 20)).toBe("pv_export");
        expect(modeKey(sell, 20.4)).toBe("pv_export");
        expect(modeKey(sell, 45)).toBe("sell");
        expect(modeKey(sell, undefined)).toBe("sell"); // no estimate: as set
        expect(modeKey(NORMAL, 20)).toBe("normal");
    });

    it("a planned sale with the pv_export reason", () => {
        expect(planActionKey({ action: "battery_sell", reason: "pv_export" })).toBe("pv_export");
        expect(planActionKey({ action: "battery_sell", reason: "battery_sell" })).toBe(
            "battery_sell",
        );
    });
});
