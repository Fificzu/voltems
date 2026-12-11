import { css, html, LitElement } from "lit";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import type { NavItem, ViewId } from "../lib/navigation";
import "./voltems-icon";

/** Vertical list of views (the "more" sheet and view). Fires `nav` with `detail.view`. */
export class VoltemsNav extends LitElement {
    static override properties = {
        items: { attribute: false },
        active: {},
    };

    declare items: readonly NavItem[];
    declare active: ViewId;

    constructor() {
        super();
        this.items = [];
        this.active = "status";
    }

    private go(view: ViewId): void {
        this.dispatchEvent(
            new CustomEvent("nav", { detail: { view }, bubbles: true, composed: true }),
        );
    }

    override render() {
        return html`<nav aria-label=${t("nav.label")}>
            ${this.items.map(
                (item) => html`<button
                    type="button"
                    aria-current=${item.id === this.active ? "page" : "false"}
                    @click=${() => this.go(item.id)}
                >
                    <voltems-icon .path=${item.icon}></voltems-icon>
                    <span>${t(`nav.${item.id}`)}</span>
                </button>`,
            )}
        </nav>`;
    }

    static override styles = css`
        :host {
            display: block;
        }
        nav {
            display: flex;
        }
        button {
            display: flex;
            align-items: center;
            border: 0;
            background: transparent;
            color: var(--vem-text-2);
            font: inherit;
            cursor: pointer;
            -webkit-tap-highlight-color: transparent;
        }
        button[aria-current="page"] {
            color: var(--vem-accent);
        }
        button:focus-visible {
            outline: 2px solid var(--vem-accent);
            outline-offset: -2px;
        }

        nav {
            flex-direction: column;
            gap: 4px;
            padding: var(--vem-space-3);
        }
        button {
            gap: var(--vem-space-3);
            min-height: 44px;
            padding: 0 var(--vem-space-3);
            border-radius: var(--vem-radius-inner);
            font-size: 14px;
            font-weight: 500;
            text-align: left;
        }
        button[aria-current="page"] {
            background: var(--vem-surface-2);
        }
    `;
}

defineOnce("voltems-nav", VoltemsNav);
