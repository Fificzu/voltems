import { css, html, LitElement, nothing } from "lit";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";

/**
 * Bottom sheet (phone) or centred modal (`variant="modal"`). Closes on backdrop click and
 * Escape and fires `closed`. Focus moves into the dialog when opened and back when closed.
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
    private returnFocus: Element | null = null;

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

    private readonly onKey = (event: KeyboardEvent): void => {
        if (event.key === "Escape") this.close();
    };

    close(): void {
        if (!this.open) return;
        this.open = false;
        this.dispatchEvent(new CustomEvent("closed", { bubbles: true, composed: true }));
    }

    protected override updated(changed: Map<string, unknown>): void {
        if (!changed.has("open")) return;
        if (this.open) {
            this.returnFocus = document.activeElement;
            window.addEventListener("keydown", this.onKey);
            this.renderRoot.querySelector<HTMLElement>("[role=dialog]")?.focus();
        } else if (changed.get("open") === true) {
            window.removeEventListener("keydown", this.onKey);
            (this.returnFocus as HTMLElement | null)?.focus?.();
        }
    }

    override disconnectedCallback(): void {
        window.removeEventListener("keydown", this.onKey);
        super.disconnectedCallback();
    }

    override render() {
        if (!this.open) return nothing;
        return html`<div class="backdrop" @click=${this.close}></div>
            <div class="dialog" role="dialog" aria-modal="true" aria-label=${this.heading} tabindex="-1">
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
            </div>`;
    }

    static override styles = css`
        :host {
            position: fixed;
            inset: 0;
            z-index: 10;
            display: none;
        }
        :host([open]) {
            display: block;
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
