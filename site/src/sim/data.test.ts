import { describe, expect, it } from "vitest";
import { fetchAll, meteoUrl, rceUrl, shiftDay, warsawDay } from "./data";

describe("simulator data", () => {
    it("takes the Warsaw calendar day, not the UTC one", () => {
        // 23:30 UTC on 9 Dec is already 10 Dec in Warsaw (CET, UTC+1).
        const late = new Date("2026-12-09T23:30:00Z");
        expect(warsawDay(late)).toBe("2026-12-10");
        expect(warsawDay(late, -7)).toBe("2026-12-03");
        expect(warsawDay(new Date("2026-03-31T21:59:00Z"), 1)).toBe("2026-04-01");
    });

    it("asks PSE for one business day and Open-Meteo for the roof", () => {
        expect(rceUrl("2026-12-09")).toContain("business_date eq '2026-12-09'");
        const url = new URL(
            meteoUrl({ latitude: 52.41, longitude: 16.93, tilt: 35, azimuth: -45 }),
        );
        expect(url.searchParams.get("latitude")).toBe("52.4");
        expect(url.searchParams.get("azimuth")).toBe("-45");
        expect(url.searchParams.get("timezone")).toBe("GMT");
        expect(url.searchParams.get("past_days")).toBe("8"); // the replayed week
        expect(url.searchParams.get("models")?.split(",").length).toBeGreaterThan(1);
    });

    it("re-dates a sample day quarter by quarter", () => {
        const moved = shiftDay(
            [{ dtime_utc: "2026-11-04 23:15:00", rce_pln: 989.7 }],
            "2026-11-05",
            "2026-12-09",
        );
        expect(moved).toEqual([{ dtime_utc: "2026-12-08 23:15:00", rce_pln: 989.7 }]);
    });
});

describe("fetching for the simulator", () => {
    const roof = { latitude: 52.4, longitude: 16.9, tilt: 35, azimuth: 0 };
    const now = new Date("2026-12-09T10:00:00Z");
    const quarter = (day: string) =>
        Array.from({ length: 96 }, (_, i) => ({ dtime_utc: `${day} 00:00:00`, rce_pln: 400 + i }));

    function stubFetch(handler: (url: string) => Response | Promise<Response>): void {
        const store = new Map<string, string>();
        globalThis.localStorage = {
            getItem: (k: string) => store.get(k) ?? null,
            setItem: (k: string, v: string) => void store.set(k, v),
        } as Storage;
        globalThis.fetch = (async (input: RequestInfo | URL) =>
            handler(String(input))) as typeof fetch;
    }

    it("flags a missing tomorrow and keeps the weather", async () => {
        stubFetch((url) => {
            if (url.startsWith("https://api.open-meteo.com")) return Response.json({ hourly: {} });
            const day = /business_date eq '([\d-]+)'/.exec(decodeURIComponent(url))?.[1] ?? "";
            return Response.json({ value: day === "2026-12-10" ? [] : quarter(day) });
        });
        const result = await fetchAll(roof, now);
        expect(result.noTomorrow).toBe(true);
        expect(result.fallbackPrices).toBe(false);
        expect(result.noWeather).toBe(false);
        expect(Object.keys(result.data.rce)).toContain("2026-12-09");
    });

    it("falls back to a sample day and the clear-sky model when the APIs fail", async () => {
        stubFetch(() => new Response("down", { status: 503 }));
        const result = await fetchAll(roof, now);
        expect(result.fallbackPrices).toBe(true);
        expect(result.noWeather).toBe(true);
        expect(result.data.rce["2026-12-09"]?.length).toBe(96);
        expect(result.data.meteo).toBeNull();
    });
});
