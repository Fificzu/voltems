import { describe, expect, it } from "vitest";
import type { HourSetting } from "../types/schedule";
import { batteryActivity, batteryEstimate, hoursMinutes } from "./battery";
import { repeatedHourOffsets, utcOffset } from "./dst";
import {
    formatEnergy,
    formatMoney,
    formatPercent,
    formatPower,
    formatPrice,
    formatTemperature,
    MISSING,
    numberLocale,
} from "./format";
import { pathForView, viewFromPath } from "./navigation";
import { isReserveTopUp } from "./schedule";

const PL = "pl";
const nb = (s: string) => s.replace(/ | /g, " ");

describe("formatMoney / formatPrice (review 20.12, 5.6)", () => {
    it("writes amounts as the eight old formatters did", () => {
        // schedule-estimate pln(): unsigned = absolute, signed = + / −
        expect(formatMoney(-4.256, { locale: PL, sign: "abs" })).toBe("4,26 zł");
        expect(formatMoney(-4.256, { locale: PL, sign: "both" })).toBe("−4,26 zł");
        expect(formatMoney(8.161, { locale: PL, sign: "both" })).toBe("+8,16 zł");
        expect(formatMoney(0, { locale: PL, sign: "both" })).toBe("0,00 zł");
        // stats: "−" for negatives only (the default), number only in the balance column
        expect(formatMoney(-3.5, { locale: PL })).toBe("−3,50 zł");
        expect(formatMoney(3.5, { locale: PL })).toBe("3,50 zł");
        expect(formatMoney(2.04, { locale: PL, sign: "both", unit: false })).toBe("+2,04");
        // schedule list and instruction: Intl's own sign
        expect(formatMoney(-0.2, { locale: PL, sign: "intl" })).toBe("-0,20 zł");
        expect(formatMoney(null)).toBe(MISSING);
        expect(formatMoney(Number.NaN)).toBe(MISSING);
    });

    it("writes prices per kWh", () => {
        expect(formatPrice(1.193715, PL)).toBe("1,19 zł/kWh");
        expect(formatPrice(0.59123, PL, 4)).toBe("0,5912 zł/kWh");
        expect(formatPrice(undefined, PL)).toBe(MISSING);
    });
});

describe("format", () => {
    it("formats power in W below 1 kW and kW above, without sign", () => {
        expect(formatPower(850.4, PL)).toBe("850 W");
        expect(nb(formatPower(-5270.417, PL))).toBe("5,27 kW");
        expect(nb(formatPower(12_345, PL))).toBe("12,3 kW");
    });

    it("never renders missing data as zero", () => {
        expect(formatPower(null, PL)).toBe(MISSING);
        expect(formatEnergy(undefined, PL)).toBe(MISSING);
        expect(formatPercent(Number.NaN, PL)).toBe(MISSING);
        expect(formatTemperature(null, PL)).toBe(MISSING);
    });

    it("formats energy, percent and temperature", () => {
        expect(nb(formatEnergy(7.3, PL))).toBe("7,30 kWh");
        expect(nb(formatEnergy(15.55, PL))).toBe("15,6 kWh");
        expect(formatPercent(72.1, PL)).toBe("72 %");
        expect(nb(formatTemperature(28.835, PL))).toBe("28,8 °C");
    });

    it("maps HA number_format to an Intl locale", () => {
        const base = { language: "pl", time_format: "24" };
        // "language" follows the UI (Polish), not HA's language (D-143).
        expect(numberLocale({ ...base, number_format: "language" })).toBe("pl-PL");
        expect(numberLocale({ ...base, language: "en", number_format: "language" })).toBe("pl-PL");
        expect(numberLocale({ ...base, number_format: "comma_decimal" })).toBe("en-US");
        expect(numberLocale({ ...base, number_format: "decimal_comma" })).toBe("de-DE");
        expect(numberLocale({ ...base, number_format: "system" })).toBeUndefined();
    });
});

describe("battery", () => {
    it("classifies activity with an idle band", () => {
        expect(batteryActivity(-5270)).toBe("charging");
        expect(batteryActivity(30)).toBe("idle");
        expect(batteryActivity(400)).toBe("discharging");
    });

    it("estimates time to full and to reserve", () => {
        // 30 kWh, 72 % -> 28 % missing = 8.4 kWh at 5.27 kW ≈ 96 min
        expect(batteryEstimate(72, -5270, 30, 20)).toEqual({ kind: "to_full", minutes: 96 });
        // 50 % -> reserve 20 % = 9 kWh at 1 kW = 540 min
        expect(batteryEstimate(50, 1000, 30, 20)).toEqual({ kind: "to_reserve", minutes: 540 });
    });

    it("returns no estimate when it is not meaningful", () => {
        expect(batteryEstimate(50, 10, 30, 20)).toBeNull();
        expect(batteryEstimate(100, -3000, 30, 20)).toBeNull();
        expect(batteryEstimate(20, 2000, 30, 20)).toBeNull();
        expect(batteryEstimate(90, 60, 30, 20)).toBeNull(); // > 48 h
    });

    it("splits minutes", () => {
        expect(hoursMinutes(96)).toEqual({ h: 1, m: 36 });
    });
});

describe("navigation", () => {
    it("maps HA route paths to views", () => {
        expect(viewFromPath("")).toBe("status");
        expect(viewFromPath("/prices")).toBe("prices");
        expect(viewFromPath("/prices/today")).toBe("prices");
        expect(viewFromPath("/nonsense")).toBe("status");
        expect(pathForView("/voltems", "status")).toBe("/voltems");
        expect(pathForView("/voltems", "stats")).toBe("/voltems/stats");
    });
});

describe("reserve top-up (D-100)", () => {
    const charge = {
        mode: "charge",
        tou_soc: 20,
        grid_charge: true,
    } as unknown as HourSetting;
    it("marks a grid charge whose target is at most the reserve", () => {
        expect(isReserveTopUp(charge, 20, 15)).toBe(true);
        expect(isReserveTopUp({ ...charge, tou_soc: 21 }, 20, 15)).toBe(false);
        expect(isReserveTopUp({ ...charge, grid_charge: false }, 20, 15)).toBe(false);
        expect(isReserveTopUp({ ...charge, mode: "normal" }, 20, 15)).toBe(false);
        expect(isReserveTopUp({ ...charge, tou_soc: 15 }, 10, 15)).toBe(true); // inverter minimum
    });
});

describe("clock change (docs/12, 4.3)", () => {
    const TZ = "Europe/Warsaw";
    it("labels the repeated 02:00 of 25.10.2026 with its UTC offset", () => {
        const starts = [
            "2026-10-24T23:00:00Z", // 01:00 CEST
            "2026-10-25T00:00:00Z", // 02:00 CEST
            "2026-10-25T01:00:00Z", // 02:00 CET
            "2026-10-25T02:00:00Z", // 03:00 CET
        ];
        const offsets = repeatedHourOffsets(starts, TZ);
        expect([...offsets]).toEqual([
            ["2026-10-25T00:00:00Z", "UTC+2"],
            ["2026-10-25T01:00:00Z", "UTC+1"],
        ]);
    });

    it("leaves ordinary days and the spring change alone", () => {
        const day = Array.from(
            { length: 24 },
            (_, h) => `2026-12-20T${String(h).padStart(2, "0")}:00:00Z`,
        );
        expect(repeatedHourOffsets(day, TZ).size).toBe(0);
        const spring = ["2026-03-29T00:00:00Z", "2026-03-29T01:00:00Z", "2026-03-29T02:00:00Z"];
        expect(repeatedHourOffsets(spring, TZ).size).toBe(0);
        expect(utcOffset("2026-07-01T12:00:00Z", "UTC")).toBe("UTC");
    });
});
