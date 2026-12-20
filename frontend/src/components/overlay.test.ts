// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { navigate } from "../lib/navigation";
import { resetOverlayHistory } from "../lib/overlay-history";
import "./voltems-overlay";
import type { VoltemsOverlay } from "./voltems-overlay";

/** History as a list of states, `back()` landing asynchronously like a browser's. */
function fakeHistory() {
    const states: unknown[] = [null];
    const push = vi.spyOn(window.history, "pushState").mockImplementation((state) => {
        states.push(state);
    });
    vi.spyOn(window.history, "replaceState").mockImplementation((state) => {
        states[states.length - 1] = state;
    });
    vi.spyOn(window.history, "state", "get").mockImplementation(() => states.at(-1) ?? null);
    const back = vi.spyOn(window.history, "back").mockImplementation(() => {
        setTimeout(() => {
            states.pop();
            window.dispatchEvent(new PopStateEvent("popstate", { state: states.at(-1) ?? null }));
        }, 0);
    });
    return { states, push, back };
}

async function overlay(parent: Node = document.body): Promise<VoltemsOverlay> {
    const el = document.createElement("voltems-overlay") as VoltemsOverlay;
    el.heading = "Test";
    parent.appendChild(el);
    el.open = true;
    await el.updateComplete;
    return el;
}

const box = (el: VoltemsOverlay) => el.shadowRoot?.querySelector(".dialog") as HTMLElement;

beforeEach(() => {
    resetOverlayHistory();
});

afterEach(() => {
    document.body.innerHTML = "";
    vi.restoreAllMocks();
});

describe("overlay (review 20.12, 5.4)", () => {
    it("is a native modal dialog with the look kept and the grabber decorative", async () => {
        fakeHistory();
        const el = await overlay();
        const layer = el.shadowRoot?.querySelector("dialog");
        expect(layer?.open).toBe(true);
        expect(layer?.getAttribute("aria-label")).toBe("Test");
        expect(el.shadowRoot?.querySelector(".grabber")?.getAttribute("aria-hidden")).toBe("true");
        expect(el.shadowRoot?.activeElement).toBe(box(el));
    });

    it("back closes only the topmost sheet", async () => {
        const history = fakeHistory();
        const outer = await overlay();
        const inner = await overlay(outer);
        expect(history.push).toHaveBeenCalledTimes(2);
        history.states.pop(); // the browser goes back one entry
        window.dispatchEvent(new PopStateEvent("popstate", { state: history.states.at(-1) }));
        await inner.updateComplete;
        expect(inner.open).toBe(false);
        expect(outer.open).toBe(true);
        expect(history.back).not.toHaveBeenCalled(); // the entry is gone already
    });

    it("Escape closes only the topmost sheet", async () => {
        fakeHistory();
        const outer = await overlay();
        const inner = await overlay(outer);
        const closed: string[] = [];
        outer.addEventListener("closed", (e) => closed.push((e.target as Element).tagName));
        box(inner).dispatchEvent(
            new KeyboardEvent("keydown", { key: "Escape", bubbles: true, composed: true }),
        );
        await inner.updateComplete;
        expect(inner.open).toBe(false);
        expect(outer.open).toBe(true);
        expect(closed).toHaveLength(1);
    });

    it("closing it otherwise takes its history entry off", async () => {
        const history = fakeHistory();
        const el = await overlay();
        el.shadowRoot?.querySelector<HTMLButtonElement>(".x")?.click();
        await el.updateComplete;
        expect(history.back).toHaveBeenCalledTimes(1);
        await vi.waitFor(() => expect(history.states).toEqual([null]));
    });

    it("a navigation from the sheet replaces its entry and is not undone", async () => {
        const history = fakeHistory();
        const el = await overlay();
        navigate("/voltems/prices");
        expect(history.states).toEqual([null, null]);
        el.open = false;
        await el.updateComplete;
        expect(history.back).not.toHaveBeenCalled();
    });

    it("a navigation right after closing waits for the back to land", async () => {
        const history = fakeHistory();
        const el = await overlay();
        el.close();
        await el.updateComplete;
        navigate("/voltems/log");
        expect(history.push).toHaveBeenCalledTimes(1); // only the sheet's entry so far
        await vi.waitFor(() => expect(history.push).toHaveBeenCalledTimes(2));
        expect(history.push).toHaveBeenLastCalledWith(null, "", "/voltems/log");
        expect(history.states).toEqual([null, null]);
    });

    it("returns focus to the opener", async () => {
        fakeHistory();
        const opener = document.createElement("button");
        document.body.appendChild(opener);
        opener.focus();
        const el = await overlay();
        expect(document.activeElement).not.toBe(opener);
        el.close();
        await el.updateComplete;
        expect(document.activeElement).toBe(opener);
    });
});

describe("pulling a phone sheet down (20.12)", () => {
    /** Phone width unless `wide`; no reduced motion. */
    function screen(wide = false) {
        vi.spyOn(window, "matchMedia").mockImplementation(
            (query: string) =>
                ({ matches: wide && query.includes("min-width") }) as unknown as MediaQueryList,
        );
    }

    function touch(target: Element, type: string, y: number, x = 10): TouchEvent {
        const point = new Touch({ identifier: 1, target, clientX: x, clientY: y });
        const event = new TouchEvent(type, {
            touches: type === "touchend" ? [] : [point],
            changedTouches: [point],
            bubbles: true,
            composed: true,
            cancelable: true,
        });
        target.dispatchEvent(event);
        return event;
    }

    /** Pulls from y=100 to y=100+dy in two moves and lets go; true when it closed. */
    async function pull(el: VoltemsOverlay, dy: number, from: Element = box(el)) {
        let closed = false;
        el.addEventListener("closed", () => {
            closed = true;
        });
        touch(from, "touchstart", 100);
        const move = touch(from, "touchmove", 100 + dy / 2);
        touch(from, "touchmove", 100 + dy);
        touch(from, "touchend", 100 + dy);
        await vi.advanceTimersByTimeAsync(250);
        return { closed, prevented: move.defaultPrevented };
    }

    beforeEach(() => {
        vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    });

    // Closing the sheets goes back in the fake history on a timer: let it land in this test.
    afterEach(async () => {
        document.body.innerHTML = "";
        await vi.runAllTimersAsync();
        vi.useRealTimers();
    });

    it("closes when pulled far, after sliding away", async () => {
        fakeHistory();
        screen();
        const el = await overlay();
        Object.defineProperty(box(el), "offsetHeight", { value: 400 });
        const result = await pull(el, 160);
        expect(result).toEqual({ closed: true, prevented: true });
        expect(el.open).toBe(false);
    });

    it("springs back from a short, slow pull", async () => {
        fakeHistory();
        screen();
        const el = await overlay();
        Object.defineProperty(box(el), "offsetHeight", { value: 600 });
        const result = await pull(el, 20);
        expect(result.closed).toBe(false);
        expect(box(el).style.transform).toBe("");
        expect(el.open).toBe(true);
    });

    it("leaves the touch to the browser when the content is scrolled, on a slider or wide", async () => {
        fakeHistory();
        screen();
        const el = await overlay();
        // happy-dom has no layout: scrollTop is stubbed.
        Object.defineProperty(box(el), "scrollTop", { value: 50, configurable: true });
        expect(await pull(el, 300)).toEqual({ closed: false, prevented: false });
        Object.defineProperty(box(el), "scrollTop", { value: 0, configurable: true });
        const slider = document.createElement("input");
        slider.type = "range";
        el.appendChild(slider);
        expect((await pull(el, 300, slider)).closed).toBe(false);
        vi.restoreAllMocks();
        fakeHistory();
        screen(true);
        expect((await pull(el, 300)).closed).toBe(false);
        expect(el.open).toBe(true);
    });
});
