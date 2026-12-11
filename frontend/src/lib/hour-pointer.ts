import type { ReactiveController, ReactiveControllerHost } from "lit";

/** Plot geometry the pointer needs: left padding and the plot width, in px. */
export interface HourPlot {
    left: number;
    width: number;
    hours: number;
}

/**
 * Hour under the pointer for the hourly charts (prices, forecast; 17.11).
 * Mouse: follows the cursor, -1 when it leaves. Touch: a finger dragged sideways moves it
 * (the SVG has `touch-action: pan-y`, so vertical drags still scroll the page and never reach
 * here); it stays on the last hour after the finger lifts. Every change fires `hour-hover`
 * (bubbles, composed) with the index. After a sideways drag the click that may follow is not
 * a tap: `takeClick()` says whether a click should count.
 */
export class HourPointer implements ReactiveController {
    index = -1;
    private scrubbed = false;

    constructor(
        private readonly host: ReactiveControllerHost & HTMLElement,
        private readonly plot: () => HourPlot,
    ) {
        host.addController(this);
    }

    hostConnected(): void {}

    /** Hour under the event, clamped to the plot (the y-axis labels count as the first hour). */
    indexAt(event: MouseEvent): number {
        const { left, width, hours } = this.plot();
        if (hours <= 0) return -1;
        const svg = event.currentTarget as Element;
        const x = event.clientX - svg.getBoundingClientRect().left;
        const index = Math.floor(((x - left) / Math.max(width, 1)) * hours);
        return Math.min(hours - 1, Math.max(0, index));
    }

    private set(index: number): void {
        if (index === this.index) return;
        this.index = index;
        this.host.requestUpdate();
        this.host.dispatchEvent(
            new CustomEvent("hour-hover", { detail: { index }, bubbles: true, composed: true }),
        );
    }

    readonly down = (event: PointerEvent): void => {
        this.scrubbed = false;
        if (event.pointerType !== "mouse") this.set(this.indexAt(event));
    };

    readonly move = (event: PointerEvent): void => {
        if (event.pointerType !== "mouse") this.scrubbed = true;
        this.set(this.indexAt(event));
    };

    readonly leave = (event: PointerEvent): void => {
        if (event.pointerType === "mouse") this.set(-1);
    };

    /** False right after a sideways drag (and resets), true for a real tap or click. */
    takeClick(): boolean {
        const tap = !this.scrubbed;
        this.scrubbed = false;
        return tap;
    }
}
