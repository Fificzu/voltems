import { css, html, LitElement, nothing, type PropertyValues } from "lit";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { popOverlay, pushOverlay } from "../lib/overlay-history";
import { classify, releaseVelocity, shouldClose, startsOnControl } from "../lib/sheet-drag";

/** Where a sheet stops being a phone sheet (the centred dialog below). */
const WIDE = "(min-width: 870px)";
/** How long the sheet takes to slide away or back after a drag. */
const SETTLE_MS = 200;

interface Drag {
    startX: number;
    startY: number;
    atTop: boolean;
    dragging: boolean;
    offset: number;
    lastY: number;
    lastT: number;
    velocity: number;
}

/** The focused element, looking into shadow roots (the opener to return focus to). */
function deepActiveElement(): HTMLElement | null {
    let active = document.activeElement;
    while (active?.shadowRoot?.activeElement) active = active.shadowRoot.activeElement;
    return active instanceof HTMLElement ? active : null;
}

/**
 * Bottom sheet (phone) or centred modal (`variant="modal"`). Closes on backdrop click, Escape
 * and "back" (Android gesture, browser button) and fires `closed`.
 *
 * A native modal `<dialog>` that fills the screen carries the backdrop and the box: the rest of
 * the page (HA's sidebar too) is inert, Tab stays inside, Escape and back close only the topmost
 * one. Focus moves into the box when opened and back to the opener when closed. Each open sheet
 * owns a history entry (lib/overlay-history), so back closes it instead of leaving the screen.
 *
 * On a phone the sheet follows a finger pulling it down (from the grabber or anywhere while its
 * content is at the top) and closes when let go far or fast enough (lib/sheet-drag).
 *
 * On a wide screen (>= 870 px) a sheet becomes a centred dialog of 680 px (chosen over
 * a right drawer, 16.11) with a sticky heading and close button, and the `footer` slot sticks
 * to the bottom. On a phone the footer is the end of the scrolling content.
 */
export class VoltemsOverlay extends LitElement {
    static override properties = {
        open: { type: Boolean, reflect: true },
        variant: { reflect: true },
        heading: {},
        footer: { type: Boolean, reflect: true },
    };

    declare open: boolean;
    declare variant: "sheet" | "modal";
    declare heading: string;
    /** Something is in the `footer` slot (an empty one takes no room). */
    declare footer: boolean;
    private opener: HTMLElement | null = null;
    /** This sheet's history entry while it is open. */
    private entry: number | undefined;
    /** The touch pulling the sheet down, while there is one. */
    private drag: Drag | undefined;
    private settleTimer: ReturnType<typeof setTimeout> | undefined;

    constructor() {
        super();
        this.open = false;
        this.variant = "sheet";
        this.heading = "";
        this.footer = false;
    }

    private onFooter(event: Event): void {
        this.footer = (event.target as HTMLSlotElement).assignedElements().length > 0;
    }

    /** Escape closes this one only: a sheet opened from it is its descendant and stops it. */
    private readonly onKey = (event: KeyboardEvent): void => {
        if (event.key !== "Escape") return;
        event.preventDefault(); // no native cancel on top of it
        event.stopPropagation();
        this.close();
    };

    /** The browser's own close request (Escape elsewhere, the Android back gesture). */
    private readonly onCancel = (event: Event): void => {
        event.preventDefault();
        this.close();
    };

    private parts(): { box: HTMLElement; backdrop: HTMLElement } | null {
        const box = this.renderRoot.querySelector<HTMLElement>(".dialog");
        const backdrop = this.renderRoot.querySelector<HTMLElement>(".backdrop");
        return box && backdrop ? { box, backdrop } : null;
    }

    private readonly onTouchStart = (event: TouchEvent): void => {
        const touch = event.touches[0];
        const parts = this.parts();
        this.drag = undefined;
        if (event.touches.length !== 1 || !touch || !parts) return;
        if (this.variant !== "sheet" || window.matchMedia(WIDE).matches) return;
        if (startsOnControl(event.composedPath())) return;
        clearTimeout(this.settleTimer);
        this.drag = {
            startX: touch.clientX,
            startY: touch.clientY,
            atTop: parts.box.scrollTop <= 0,
            dragging: false,
            offset: 0,
            lastY: touch.clientY,
            lastT: event.timeStamp,
            velocity: 0,
        };
    };

    /** Not passive: a drag stops the browser from scrolling or overscrolling the page. */
    private readonly onTouchMove = {
        passive: false,
        handleEvent: (event: TouchEvent): void => {
            const drag = this.drag;
            const touch = event.touches[0];
            const parts = this.parts();
            if (!drag || !touch || !parts) return;
            const dx = touch.clientX - drag.startX;
            const dy = touch.clientY - drag.startY;
            if (!drag.dragging) {
                const gesture = classify(dx, dy, drag.atTop);
                if (gesture === "ignore") {
                    this.drag = undefined;
                    return;
                }
                // Down at the top: nothing to scroll, keep the browser from claiming the touch.
                if (gesture === "pending") {
                    if (drag.atTop && dy > Math.abs(dx) && event.cancelable) event.preventDefault();
                    return;
                }
                drag.dragging = true;
                parts.box.style.transition = "none";
                parts.backdrop.style.transition = "none";
            }
            if (event.cancelable) event.preventDefault();
            const elapsed = event.timeStamp - drag.lastT;
            if (elapsed > 0) drag.velocity = (touch.clientY - drag.lastY) / elapsed;
            drag.lastY = touch.clientY;
            drag.lastT = event.timeStamp;
            drag.offset = Math.max(0, dy);
            const height = parts.box.offsetHeight || 1;
            parts.box.style.transform = `translateY(${drag.offset}px)`;
            parts.backdrop.style.opacity = String(1 - Math.min(1, drag.offset / height) * 0.8);
        },
    };

    private readonly onTouchEnd = (event: TouchEvent): void => {
        const drag = this.drag;
        this.drag = undefined;
        const parts = this.parts();
        if (!drag?.dragging || !parts) return;
        const velocity = releaseVelocity(drag.velocity, event.timeStamp - drag.lastT);
        const closing =
            event.type === "touchend" &&
            shouldClose(drag.offset, velocity, parts.box.offsetHeight || 1);
        if (closing && window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
            this.close();
            return;
        }
        const ease = closing ? "ease-in" : "ease-out";
        parts.box.style.transition = `transform ${SETTLE_MS}ms ${ease}`;
        parts.backdrop.style.transition = `opacity ${SETTLE_MS}ms ${ease}`;
        parts.box.style.transform = closing ? "translateY(100%)" : "";
        parts.backdrop.style.opacity = closing ? "0" : "";
        this.settleTimer = setTimeout(() => {
            if (closing) {
                this.close();
                return;
            }
            parts.box.style.transition = "";
            parts.backdrop.style.transition = "";
        }, SETTLE_MS);
    };

    close(): void {
        if (!this.open) return;
        this.open = false;
        this.dispatchEvent(new CustomEvent("closed", { bubbles: true, composed: true }));
    }

    protected override updated(changed: PropertyValues<this>): void {
        if (!changed.has("open")) return;
        if (this.open) this.show();
        else if (changed.get("open") === true) this.hide(true);
    }

    private show(): void {
        const layer = this.renderRoot.querySelector("dialog");
        if (!layer) return;
        this.opener ??= deepActiveElement();
        if (layer.open) layer.removeAttribute("open"); // reconnected: modal again
        try {
            layer.showModal();
        } catch {
            layer.setAttribute("open", ""); // not in a document yet: shown, not modal
        }
        this.entry ??= pushOverlay(() => this.close());
        this.renderRoot.querySelector<HTMLElement>(".dialog")?.focus();
    }

    private hide(restoreFocus: boolean): void {
        clearTimeout(this.settleTimer);
        this.drag = undefined;
        if (this.entry !== undefined) popOverlay(this.entry);
        this.entry = undefined;
        const opener = this.opener;
        this.opener = null;
        if (restoreFocus && opener?.isConnected) opener.focus();
    }

    override connectedCallback(): void {
        super.connectedCallback();
        if (this.open && this.hasUpdated) void this.updateComplete.then(() => this.show());
    }

    override disconnectedCallback(): void {
        this.hide(false);
        super.disconnectedCallback();
    }

    override render() {
        if (!this.open) return nothing;
        return html`<dialog
            class="layer"
            aria-label=${this.heading}
            @keydown=${this.onKey}
            @cancel=${this.onCancel}
            @close=${() => this.close()}
        >
            <div class="backdrop" @click=${this.close}></div>
            <div
                class="dialog"
                tabindex="-1"
                @touchstart=${this.onTouchStart}
                @touchmove=${this.onTouchMove}
                @touchend=${this.onTouchEnd}
                @touchcancel=${this.onTouchEnd}
            >
                ${this.variant === "sheet" ? html`<div class="grabber" aria-hidden="true"></div>` : nothing}
                <div class="head">
                    ${this.heading ? html`<h2>${this.heading}</h2>` : html`<span></span>`}
                    <button type="button" class="x" aria-label=${t("overlay.close")} @click=${this.close}>
                        ✕
                    </button>
                </div>
                <slot></slot>
                <div class="foot">
                    <slot name="footer" @slotchange=${(e: Event) => this.onFooter(e)}></slot>
                </div>
            </div>
        </dialog>`;
    }

    static override styles = css`
        :host {
            display: contents;
        }
        /* The native dialog only fills the screen; .backdrop and .dialog look as before. */
        .layer {
            position: fixed;
            inset: 0;
            z-index: 10;
            box-sizing: border-box;
            width: 100%;
            height: 100%;
            max-width: none;
            max-height: none;
            margin: 0;
            padding: 0;
            border: 0;
            background: transparent;
            color: inherit;
            overflow: hidden;
            overscroll-behavior: contain;
        }
        .layer::backdrop {
            background: transparent;
        }
        .backdrop {
            position: absolute;
            inset: 0;
            background: rgb(0 0 0 / 0.5);
        }
        .dialog {
            position: absolute;
            box-sizing: border-box;
            padding: var(--vem-space-4) var(--vem-space-4) var(--vem-space-6);
            background: var(--vem-surface-1);
            border: 1px solid var(--vem-border);
            color: var(--vem-text);
            outline: none;
            max-height: 85vh;
            overflow: auto;
            overscroll-behavior: contain;
        }
        :host([variant="sheet"]) .dialog {
            left: 0;
            right: 0;
            bottom: 0;
            border-radius: var(--vem-radius-card) var(--vem-radius-card) 0 0;
            padding-bottom: calc(var(--vem-space-6) + env(safe-area-inset-bottom, 0px));
            animation: rise 0.2s ease-out;
        }
        :host([variant="modal"]) .dialog {
            left: 50%;
            top: 50%;
            width: min(92vw, 440px);
            transform: translate(-50%, -50%);
            border-radius: var(--vem-radius-card);
        }
        /* Decorative for screen readers; on a phone the sheet is pulled down by it (or anywhere). */
        .grabber {
            width: 36px;
            height: 4px;
            margin: 0 auto var(--vem-space-3);
            border-radius: 2px;
            background: var(--vem-surface-3);
        }
        h2 {
            margin: 0 0 var(--vem-space-3);
            font-size: 17px;
            font-weight: 600;
        }
        .head {
            display: flex;
            align-items: flex-start;
            gap: var(--vem-space-2);
        }
        .head h2,
        .head > span {
            flex: 1;
        }
        .x {
            display: none;
        }
        :host(:not([footer])) .foot {
            display: none;
        }
        @media (min-width: 870px) {
            :host([variant="sheet"]) .head {
                position: sticky;
                top: calc(-1 * var(--vem-space-5));
                z-index: 1;
                margin: calc(-1 * var(--vem-space-5)) calc(-1 * var(--vem-space-5)) var(--vem-space-4);
                padding: var(--vem-space-4) var(--vem-space-5) var(--vem-space-3);
                background: var(--vem-surface-1);
                border-bottom: 1px solid var(--vem-border);
                align-items: center;
            }
            :host([variant="sheet"]) .head h2 {
                margin: 0;
            }
            /* The footer slot sticks to the bottom like the heading to the top. */
            :host([variant="sheet"]) .foot {
                position: sticky;
                bottom: calc(-1 * var(--vem-space-5));
                z-index: 1;
                margin: var(--vem-space-4) calc(-1 * var(--vem-space-5)) calc(-1 * var(--vem-space-5));
                padding: var(--vem-space-3) var(--vem-space-5) var(--vem-space-4);
                background: var(--vem-surface-1);
                border-top: 1px solid var(--vem-border);
            }
            .x {
                position: relative;
                display: inline-grid;
                place-items: center;
                width: 32px;
                height: 32px;
                border: 0;
                border-radius: 50%;
                background: var(--vem-surface-3);
                color: var(--vem-text-2);
                font: inherit;
                cursor: pointer;
            }
            .x:hover {
                color: var(--vem-text);
            }
            /* 44 px to tap, the button still looks 32 px. */
            .x::before {
                content: "";
                position: absolute;
                inset: -6px;
                border-radius: 50%;
            }
            :host([variant="sheet"]) .grabber {
                display: none;
            }
            :host([variant="sheet"]) .dialog {
                padding: var(--vem-space-5);
            }
            :host([variant="sheet"]) .dialog {
                top: 50%;
                bottom: auto;
                left: 50%;
                right: auto;
                width: min(92vw, 680px);
                max-height: 85vh;
                transform: translate(-50%, -50%);
                border-radius: var(--vem-radius-card);
                animation: none;
            }
        }
        @keyframes rise {
            from {
                transform: translateY(24px);
                opacity: 0;
            }
        }
        @media (prefers-reduced-motion: reduce) {
            .dialog {
                animation: none !important;
            }
        }
    `;
}

defineOnce("voltems-overlay", VoltemsOverlay);
