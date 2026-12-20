// @vitest-environment happy-dom
import { describe, expect, it } from "vitest";
import {
    CLOSE_MAX_PX,
    classify,
    DRAG_SLOP_PX,
    FLICK_MIN_PX,
    releaseVelocity,
    STILL_MS,
    shouldClose,
    startsOnControl,
} from "./sheet-drag";

describe("swipe down to close a sheet (20.12)", () => {
    it("waits out a tap's jitter, then drags only down, mostly vertical, at the top", () => {
        expect(classify(2, DRAG_SLOP_PX - 1, true)).toBe("pending");
        expect(classify(3, 20, true)).toBe("drag");
        expect(classify(3, 20, false)).toBe("ignore"); // content scrolled: the browser scrolls
        expect(classify(0, -20, true)).toBe("ignore"); // up: scrolling the content
        expect(classify(20, 12, true)).toBe("ignore"); // sideways: a table or a chart
    });

    it("closes past a quarter of the height, at most 160 px, or after a flick", () => {
        expect(shouldClose(99, 0, 400)).toBe(false);
        expect(shouldClose(100, 0, 400)).toBe(true);
        expect(shouldClose(CLOSE_MAX_PX, 0, 2000)).toBe(true);
        expect(shouldClose(FLICK_MIN_PX, 0.6, 400)).toBe(true);
        expect(shouldClose(FLICK_MIN_PX - 1, 2, 400)).toBe(false);
        expect(shouldClose(0, 5, 400)).toBe(false);
    });

    it("a finger that rested before lifting is no flick", () => {
        expect(releaseVelocity(1.2, STILL_MS)).toBe(1.2);
        expect(releaseVelocity(1.2, STILL_MS + 1)).toBe(0);
    });

    it("leaves form controls their own touch", () => {
        const input = document.createElement("input");
        input.type = "range";
        const div = document.createElement("div");
        expect(startsOnControl([input, div])).toBe(true);
        expect(startsOnControl([div, document.createElement("button")])).toBe(false);
    });
});
