import { css, html, LitElement } from "lit";
import { defineOnce } from "../define";
import "./voltems-icon";

export interface SegmentOption {
    value: string;
    label: string;
    /** MDI path shown before the label. */
    icon?: string;
    /** Small accent dot in the corner (e.g. unsaved changes); does not change the width. */
    dot?: boolean;
}

/**
 * Pill segmented control (06a). Fires `value-changed` with `detail.value`. `small` for headers,
 * `disabled` while the change it started is in flight.
 */
export class VoltemsSegmented extends LitElement {
    static override properties = {
        options: { attribute: false },
        value: {},
        label: {},
        small: { type: Boolean, reflect: true },
        disabled: { type: Boolean, reflect: true },
    };

    declare options: SegmentOption[];
    declare value: string;
    declare label: string;
    declare small: boolean;
    declare disabled: boolean;

    constructor() {
        super();
        this.options = [];
        this.value = "";
        this.label = "";
        this.small = false;
        this.disabled = false;
    }

    private select(value: string): void {
        if (value === this.value || this.disabled) return;
        this.value = value;
        this.dispatchEvent(
            new CustomEvent("value-changed", { detail: { value }, bubbles: true, composed: true }),
        );
    }

    private onKey(event: KeyboardEvent): void {
        const index = this.options.findIndex((o) => o.value === this.value);
        const step = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
        if (!step || index < 0) return;
        event.preventDefault();
        const next = this.options[(index + step + this.options.length) % this.options.length];
        if (next) this.select(next.value);
    }

    override render() {
        return html`<div role="radiogroup" aria-label=${this.label} @keydown=${this.onKey}>
            ${this.options.map(
                (o) =>
                    html`<button
                        type="button"
                        role="radio"
                        aria-checked=${o.value === this.value ? "true" : "false"}
                        tabindex=${o.value === this.value ? 0 : -1}
                        ?disabled=${this.disabled}
                        @click=${() => this.select(o.value)}
                    >
                        ${o.icon ? html`<voltems-icon .path=${o.icon}></voltems-icon>` : ""}${o.label}
                        ${o.dot ? html`<span class="dot" aria-label="*"></span>` : ""}
                    </button>`,
            )}
        </div>`;
    }

    static override styles = css`
        div {
            display: inline-flex;
            gap: 4px;
            padding: 4px;
            border-radius: var(--vem-radius-pill);
            background: var(--vem-surface-3);
            border: 1px solid var(--vem-border);
        }
        button {
            min-height: 36px;
            padding: 0 16px;
            border: 0;
            border-radius: var(--vem-radius-pill);
            background: transparent;
            color: var(--vem-text-2);
            font: inherit;
            font-size: 14px;
            font-weight: 500;
            cursor: pointer;
        }
        button {
            display: inline-flex;
            align-items: center;
            gap: 6px;
            position: relative;
        }
        .dot {
            position: absolute;
            top: 3px;
            right: 4px;
            width: 6px;
            height: 6px;
            border-radius: 50%;
            background: var(--vem-accent);
        }
        voltems-icon {
            --vem-icon-size: 18px;
        }
        :host([small]) div {
            padding: 3px;
            gap: 2px;
        }
        :host([small]) button {
            min-height: 28px;
            padding: 0 10px;
            font-size: 12px;
        }
        /* 44 px to tap, the segment still looks 36 px (28 px when small). */
        button::before {
            content: "";
            position: absolute;
            inset: -4px 0;
        }
        :host([small]) button::before {
            inset: -8px 0;
        }
        :host([small]) voltems-icon {
            --vem-icon-size: 15px;
        }
        button[aria-checked="true"] {
            background: var(--vem-surface-1);
            color: var(--vem-text);
            box-shadow: 0 1px 2px rgb(0 0 0 / 0.25);
        }
        button:disabled {
            cursor: default;
        }
        :host([disabled]) div {
            opacity: 0.6;
        }
        button:focus-visible {
            outline: 2px solid var(--vem-accent);
            outline-offset: 1px;
        }
    `;
}

defineOnce("voltems-segmented", VoltemsSegmented);
