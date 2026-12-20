/**
 * History entries of open sheets: "back" (the Android gesture in the Companion app, the browser
 * button) closes the topmost sheet instead of leaving the screen.
 *
 * Opening pushes an entry with the same URL, so HA's router sees no change. Back lands on the
 * entry below and closes every sheet opened after it. Closing a sheet any other way takes its
 * entry off with `history.back()`, but only while it is still on top: after a navigation the
 * entry is not ours any more and stays. Navigation waits for such a pending back
 * (`afterOverlayBack`), otherwise the late back would undo it.
 */

const KEY = "voltemsOverlay";
/** A back that never reports (no popstate) must not hold navigation for good. */
const SETTLE_MS = 600;

interface Entry {
    id: number;
    close: () => void;
}

const stack: Entry[] = [];
let lastId = 0;
let pendingBacks = 0;
let settleTimer: ReturnType<typeof setTimeout> | undefined;
let waiting: (() => void)[] = [];
let installed = false;

function entryId(state: unknown): number | undefined {
    const id = (state as Record<string, unknown> | null)?.[KEY];
    return typeof id === "number" ? id : undefined;
}

function settle(): void {
    pendingBacks = 0;
    clearTimeout(settleTimer);
    settleTimer = undefined;
    const run = waiting;
    waiting = [];
    for (const fn of run) fn();
}

function onPopState(event: PopStateEvent): void {
    if (pendingBacks > 0) {
        pendingBacks -= 1;
        if (pendingBacks === 0) settle();
        return;
    }
    // Every sheet opened after the entry we landed on is closed (normally just the topmost).
    const landed = entryId(event.state) ?? 0;
    for (let i = stack.length - 1; i >= 0; i--) {
        const entry = stack[i];
        if (!entry || entry.id <= landed) continue;
        stack.splice(i, 1);
        entry.close();
    }
}

function install(): void {
    if (installed) return;
    installed = true;
    window.addEventListener("popstate", onPopState);
}

/** A sheet opened: give it a history entry; `close` runs when back takes the entry away. */
export function pushOverlay(close: () => void): number {
    install();
    lastId += 1;
    stack.push({ id: lastId, close });
    window.history.pushState({ [KEY]: lastId }, "", window.location.href);
    return lastId;
}

/** A sheet closed by itself (✕, backdrop, Escape, its owner): drop its entry if still on top. */
export function popOverlay(id: number): void {
    const index = stack.findIndex((e) => e.id === id);
    if (index < 0) return; // closed by back: the entry is gone already
    stack.splice(index, 1);
    if (entryId(window.history.state) !== id) return; // a navigation went on top of it
    pendingBacks += 1;
    clearTimeout(settleTimer);
    settleTimer = setTimeout(settle, SETTLE_MS);
    window.history.back();
}

/** The current history entry belongs to an open sheet (navigation replaces it, see navigate). */
export function overlayOnTop(): boolean {
    return entryId(window.history.state) !== undefined;
}

/** Run `fn` once the backs of closed sheets have landed (at once when there are none). */
export function afterOverlayBack(fn: () => void): void {
    if (pendingBacks === 0) fn();
    else waiting.push(fn);
}

/** Tests: forget every entry. */
export function resetOverlayHistory(): void {
    stack.length = 0;
    settle();
}
