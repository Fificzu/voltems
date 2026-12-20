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
