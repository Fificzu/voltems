// @vitest-environment happy-dom
import { describe, expect, it } from "vitest";
import type { ForecastResponse, ForecastSummary } from "../types/payload";
import "./forecast-cards";
import { dayTime, type VoltemsForecastSummary } from "./forecast-cards";

function data(summary: Partial<ForecastSummary>): ForecastResponse {
    return {
        day: "2026-11-12",
        revision: 1,
        solcast: null,
        consumption: { history_days: 30, learning: false },
        accuracy: null,
        summary: {
            pv_p50: 1.63,
            pv_p10: 0.5,
            pv_p90: 2.4,
            pv_complete: true,
            load: 30,
            produced: 0.1,
            remaining: 1.15,
            realization: null,
            expected_so_far: 0.48,
            ...summary,
        },
        rows: [],
    };
}

async function tiles(summary: Partial<ForecastSummary>): Promise<string[]> {
    const el = document.createElement("voltems-forecast-summary") as VoltemsForecastSummary;
    el.data = data(summary);
    el.day = "today";
    el.locale = "pl";
    document.body.appendChild(el);
    await el.updateComplete;
    const all = [
        ...(el.shadowRoot?.querySelectorAll("voltems-stat-tile") ?? []),
    ] as (HTMLElement & {
        updateComplete: Promise<void>;
    })[];
    await Promise.all(all.map((t) => t.updateComplete));
    return all.map((t) => (t.shadowRoot?.textContent ?? "").replace(/\s+/g, " ").trim());
}

describe("forecast tiles of today", () => {
    it("say what remaining and realization are made of; too early for a ratio (12.11)", async () => {
        const [, , remaining, realization] = await tiles({});
        expect(remaining).toContain("Pozostało");
        expect(remaining).toContain("prognoza od teraz");
        expect(realization).toContain("Realizacja do teraz");
        expect(realization).toContain("za wcześnie: 0,10 z 0,48 kWh");
    });

    it("show the ratio with its parts once the forecast so far is large enough", async () => {
        const [, , , realization] = await tiles({
            produced: 0.3,
            expected_so_far: 0.6,
            realization: 0.5,
        });
        expect(realization).toContain("50");
        expect(realization).toContain("0,30 z 0,60 kWh");
        expect(realization).not.toContain("za wcześnie");
    });
});

describe("source times (18.11)", () => {
    const tz = "Europe/Warsaw";
    const now = new Date("2026-11-17T23:05:00Z"); // 00:05 on 18.11 in Warsaw

    it("labels today, tomorrow, yesterday and other days", () => {
        expect(dayTime("2026-11-17T23:30:00Z", now, tz)).toBe("00:30");
        expect(dayTime("2026-11-18T23:30:00Z", now, tz)).toBe("jutro 00:30");
        expect(dayTime("2026-11-17T21:58:00Z", now, tz)).toBe("wczoraj 22:58");
        expect(dayTime("2026-11-15T21:58:00Z", now, tz)).toBe("15.11 22:58");
    });
});

describe("consumption learning (D-133)", () => {
    async function source(consumption: ForecastResponse["consumption"]): Promise<string> {
        const el = document.createElement("voltems-forecast-source") as HTMLElement & {
            data: ForecastResponse;
            updateComplete: Promise<boolean>;
        };
        el.data = { ...data({}), consumption };
        document.body.appendChild(el);
        await el.updateComplete;
        return el.shadowRoot?.textContent?.replace(/\s+/g, " ") ?? "";
    }

    it("waits for temperature days and says how long full adaptation takes", async () => {
        const text = await source({
            history_days: 30,
            learning: false,
            full_days: 28,
            model: "v2",
            heating: true,
            temperature_days: 9,
            temperature_needed: 14,
            accuracy: 0.86,
        });
        expect(text).toContain("uczę się (9 z 14 dni pomiaru)");
        expect(text).toContain("Trafność zużycia (7 dni)");
        expect(text).toContain("86");
        expect(text).toContain("Pełna adaptacja");
    });

    it("runs on the temperature and credits Open-Meteo", async () => {
        const text = await source({
            history_days: 30,
            learning: false,
            full_days: 28,
            model: "v3",
            heating: true,
            temperature_days: 28,
            temperature_needed: 14,
            open_meteo: true,
            accuracy: null,
        });
        expect(text).toContain("z temperaturą, 30 dni historii");
        expect(text).toContain("uczona z 28 dni pomiaru");
        expect(text).not.toContain("Pełna adaptacja");
        expect(text).toContain("Open-Meteo.com");
    });
});
