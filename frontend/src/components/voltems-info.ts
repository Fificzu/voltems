import { css, html, LitElement, nothing } from "lit";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";

/**
 * A small "?" next to a term: a tap shows a short plain explanation in a bubble below it; a tap
 * again, outside or Escape hides it. The "?" looks 18 px, its hit area is 44 px.
 */
export class VoltemsInfo extends LitElement {
    static override properties = {
        text: {},
        open: { state: true },
    };

    declare text: string;
    declare open: boolean;

    constructor() {
        super();
        this.text = "";
        this.open = false;
    }

    private readonly onOutside = (event: Event): void => {
        if (!event.composedPath().includes(this)) this.open = false;
    };

    private readonly onKey = (event: KeyboardEvent): void => {
        if (event.key !== "Escape" || !this.open) return;
        event.stopPropagation(); // a sheet around it stays open
        this.open = false;
    };

    protected override updated(changed: Map<string, unknown>): void {
        if (!changed.has("open")) return;
        if (this.open) document.addEventListener("click", this.onOutside, true);
        else document.removeEventListener("click", this.onOutside, true);
    }

    override disconnectedCallback(): void {
        document.removeEventListener("click", this.onOutside, true);
        super.disconnectedCallback();
    }

    override render() {
        return html`<button
                type="button"
                class="q"
                aria-label=${t("common.info")}
                aria-expanded=${this.open ? "true" : "false"}
                @click=${() => {
                    this.open = !this.open;
                }}
                @keydown=${this.onKey}
            >
                ?
            </button>
            ${this.open ? html`<span class="tip" role="note">${this.text}</span>` : nothing}`;
    }

    static override styles = css`
        :host {
            position: relative;
            display: inline-flex;
            vertical-align: middle;
        }
        .q {
            position: relative;
            display: inline-grid;
            place-items: center;
            width: 18px;
            height: 18px;
            padding: 0;
            border: 1px solid var(--vem-border);
            border-radius: 50%;
            background: transparent;
            color: var(--vem-text-2);
            font: inherit;
            font-size: 11px;
            font-weight: 700;
            line-height: 1;
            cursor: pointer;
        }
        /* 44 px to tap, the look stays 18 px. */
        .q::before {
            content: "";
            position: absolute;
            inset: -13px;
        }
        .q:focus-visible {
            outline: 2px solid var(--vem-accent);
            outline-offset: 2px;
        }
        .tip {
            position: absolute;
            top: calc(100% + 8px);
            right: -8px;
            z-index: 5;
            width: max-content;
            max-width: min(280px, 80vw);
            padding: var(--vem-space-2) var(--vem-space-3);
            border-radius: var(--vem-radius-inner);
            border: 1px solid var(--vem-border);
            background: var(--vem-surface-1);
            box-shadow: 0 4px 16px rgb(0 0 0 / 0.25);
            color: var(--vem-text);
            font-size: 12px;
            font-weight: 400;
            line-height: 1.45;
            text-align: left;
            white-space: normal;
        }
    `;
}

defineOnce("voltems-info", VoltemsInfo);
