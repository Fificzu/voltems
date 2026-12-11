import { describe, expect, it } from "vitest";
import { clockParts, momentOf, STEPS, stepIndex, warsawMidnight } from "./clock";

describe("simulator clock", () => {
    it("finds the Warsaw midnight in winter, summer and on DST days", () => {
        expect(warsawMidnight(new Date("2026-12-09T13:00:00Z")).toISOString()).toBe(
            "2026-12-08T23:00:00.000Z",
        );
        expect(warsawMidnight(new Date("2026-07-01T13:00:00Z")).toISOString()).toBe(
            "2026-06-30T22:00:00.000Z",
        );
        expect(warsawMidnight(new Date("2026-10-25T12:00:00Z")).toISOString()).toBe(
            "2026-10-24T22:00:00.000Z",
        );
    });

    it("maps half hours to moments and back over two days", () => {
        const midnight = warsawMidnight(new Date("2026-12-09T13:00:00Z"));
        expect(STEPS).toBe(96);
        expect(stepIndex(new Date("2026-12-09T13:10:00Z"), midnight)).toBe(28); // 14:10 local
        expect(stepIndex(momentOf(30, midnight), midnight)).toBe(30);
        expect(stepIndex(new Date("2026-12-20T00:00:00Z"), midnight)).toBe(95);
        // The clock shows the moment itself: 23:00, 23:30, 0:00 (not the middle of the hour).
        expect(clockParts(momentOf(46, midnight))).toMatchObject({ hour: "23", minute: "00" });
        expect(clockParts(momentOf(47, midnight))).toMatchObject({ hour: "23", minute: "30" });
        expect(clockParts(momentOf(48, midnight))).toMatchObject({ hour: "00", minute: "00" });
    });
});
