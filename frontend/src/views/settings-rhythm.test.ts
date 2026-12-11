import { describe, expect, it } from "vitest";
import { nextRhythm, shortDate } from "./settings-rhythm";

describe("day rhythm", () => {
    it("cycles automat -> morning -> evening -> automat", () => {
        expect(nextRhythm(null)).toBe("morning");
        expect(nextRhythm("morning")).toBe("evening");
        expect(nextRhythm("evening")).toBeNull();
    });

    it("formats a short date", () => {
        expect(shortDate("2026-11-25")).toBe("25.11");
        expect(shortDate("2026-12-01")).toBe("1.12");
    });
});
