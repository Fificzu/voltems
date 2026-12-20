/**
 * Swipe down to close a phone sheet (20.12): the decisions, without the DOM.
 *
 * A touch becomes a drag only when it goes down more than sideways while the sheet's content is
 * scrolled to the top; otherwise it stays the browser's (scrolling, a slider, a tap). Released,
 * the drag closes the sheet past a quarter of its height (at most 160 px) or after a flick.
 */

/** Movement before a touch is a tap no more. */
export const DRAG_SLOP_PX = 6;
/** Share of the sheet's height to pull before letting go closes it. */
export const CLOSE_FRACTION = 0.25;
/** A tall sheet closes after this much even if it is less than the share. */
export const CLOSE_MAX_PX = 160;
/** A flick: px per ms at release. */
export const FLICK_PX_MS = 0.5;
/** A flick still has to move the sheet a little. */
export const FLICK_MIN_PX = 24;
/** A finger that stopped this long before lifting has no speed left. */
export const STILL_MS = 80;

export type Gesture = "pending" | "drag" | "ignore";

/** What a touch that moved (dx, dy) from its start becomes; atTop: content scrolled to the top. */
export function classify(dx: number, dy: number, atTop: boolean): Gesture {
    if (Math.abs(dx) < DRAG_SLOP_PX && Math.abs(dy) < DRAG_SLOP_PX) return "pending";
    if (!atTop || dy <= 0 || Math.abs(dx) >= Math.abs(dy)) return "ignore";
    return "drag";
}

/** Speed at release: none if the finger rested before lifting. */
export function releaseVelocity(pxPerMs: number, msSinceLastMove: number): number {
    return msSinceLastMove > STILL_MS ? 0 : pxPerMs;
}

/** Whether a drag let go at this offset and speed closes a sheet of this height. */
export function shouldClose(offset: number, pxPerMs: number, height: number): boolean {
    if (offset <= 0) return false;
    if (offset >= Math.min(height * CLOSE_FRACTION, CLOSE_MAX_PX)) return true;
    return pxPerMs >= FLICK_PX_MS && offset >= FLICK_MIN_PX;
}

/** Form controls keep their own touch (sliders, text selection, number fields). */
export function startsOnControl(path: EventTarget[]): boolean {
    return path.some(
        (node) =>
            node instanceof HTMLElement &&
            (node.matches("input, select, textarea, [contenteditable='true']") ||
                node.isContentEditable),
    );
}
