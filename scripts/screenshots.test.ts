import { describe, expect, it } from "vitest";
import { mixHtml, SHOTS, shotPath, shotUrl } from "./screenshots.ts";

describe("README screenshots", () => {
    it("builds preview URLs: narrow on a phone only, dark by default", () => {
        const base = "http://localhost:5173/preview/";
        const phone = new URL(shotUrl(base, { view: "stats", device: "mobile" }));
        expect(phone.searchParams.get("narrow")).toBe("1");
        expect(phone.searchParams.get("theme")).toBe("dark");
        expect(phone.searchParams.get("view")).toBe("stats");
        expect(phone.searchParams.get("mode")).toBe("auto");
        expect(phone.searchParams.get("control")).toBe("on");
        const desk = new URL(shotUrl(base, { view: "", device: "desktop", scenario: "sunny" }));
        expect(desk.searchParams.has("narrow")).toBe(false);
        expect(desk.searchParams.get("scenario")).toBe("sunny");
        expect(desk.searchParams.has("view")).toBe(false);
    });

    it("shoots the main views on both devices, each path once", () => {
        const paths = SHOTS.map(shotPath);
        expect(new Set(paths).size).toBe(paths.length);
        for (const device of ["mobile", "desktop"]) {
            for (const name of ["start", "prices", "forecast", "schedule", "stats"]) {
                expect(paths).toContain(`${device}/${name}.png`);
            }
        }
    });

    it("mix puts the desktop behind two phones", () => {
        const html = mixHtml("d.png", "a.png", "b.png");
        expect(html.indexOf('src="d.png"')).toBeLessThan(html.indexOf('src="a.png"'));
        expect(html.indexOf('src="a.png"')).toBeLessThan(html.indexOf('src="b.png"'));
    });
});
