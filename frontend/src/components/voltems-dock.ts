import { css, html, LitElement } from "lit";
import { defineOnce } from "../define";
import { lookup, t } from "../i18n/i18n";
import pl from "../i18n/pl.json";
import type { NavItem, ViewId } from "../lib/navigation";
import "./voltems-icon";

/**
 * Floating, centred glass dock (D-036): one navigation pattern on phone and desktop, clearly
 * separate from HA's own sidebar. The active item is highlighted by an indicator that slides
 * between items. Fires `nav` with `detail.view`.
 *
 * `compact`: icon above label (phone, five items); otherwise icon beside label (desktop).
 */
export class VoltemsDock extends LitElement {
    static override properties = {
        items: { attribute: false },
        active: {},
        compact: { type: Boolean, reflect: true },
    };

    declare items: readonly NavItem[];
    declare active: ViewId;
    declare compact: boolean;

    constructor() {
        super();
        this.items = [];
        this.active = "status";
        this.compact = false;
    }

    private go(view: ViewId): void {
        this.dispatchEvent(
            new CustomEvent("nav", { detail: { view }, bubbles: true, composed: true }),
        );
    }

    /** The compact (phone) dock has ~66 px per item; long names get a short variant there. */
    private label(view: ViewId): string {
        const short = this.compact ? lookup(pl, `nav_short.${view}`) : undefined;
        return short ?? t(`nav.${view}`);
    }

    /** Move the indicator under the active button (after layout). */
    protected override updated(): void {
        const indicator = this.renderRoot.querySelector<HTMLElement>(".indicator");
        const button = this.renderRoot.querySelector<HTMLElement>("button[aria-current='page']");
        if (!indicator) return;
        if (!button) {
            indicator.style.opacity = "0";
            return;
        }
        indicator.style.opacity = "1";
        indicator.style.transform = `translateX(${button.offsetLeft}px)`;
        indicator.style.width = `${button.offsetWidth}px`;
    }

    override render() {
        return html`<nav aria-label=${t("nav.label")}>
            <span class="indicator" aria-hidden="true"></span>
            ${this.items.map(
                (item) => html`<button
                    type="button"
                    aria-current=${item.id === this.active ? "page" : "false"}
                    @click=${() => this.go(item.id)}
                >
                    <voltems-icon .path=${item.icon}></voltems-icon>
                    <span class="text">${this.label(item.id)}</span>
                </button>`,
            )}
        </nav>`;
    }

    static override styles = css`
        :host {
            display: block;
            pointer-events: auto;
        }
        nav {
            position: relative;
            display: flex;
            gap: 2px;
            padding: 6px;
            border-radius: 26px;
            border: 1px solid var(--vem-border);
            background: var(--vem-surface-2);
            box-shadow:
                0 12px 32px rgb(0 0 0 / 0.38),
                inset 0 1px 0 rgb(255 255 255 / 0.06);
        }
        @supports (backdrop-filter: blur(1px)) {
            nav {
                background: var(--vem-glass);
                backdrop-filter: blur(22px) saturate(1.5);
            }
        }
        /* soft accent rim on top of the glass */
        nav::before {
            content: "";
            position: absolute;
            inset: -1px;
            border-radius: inherit;
            padding: 1px;
            background: linear-gradient(135deg, rgb(255 255 255 / 0.16), transparent 40%, var(--vem-glow));
            -webkit-mask:
                linear-gradient(#000 0 0) content-box,
                linear-gradient(#000 0 0);
            -webkit-mask-composite: xor;
            mask-composite: exclude;
            pointer-events: none;
        }
        .indicator {
            position: absolute;
            top: 6px;
            bottom: 6px;
            left: 0;
            width: 0;
            border-radius: 20px;
            background: var(--vem-surface-3);
            box-shadow: inset 0 1px 0 rgb(255 255 255 / 0.06);
            transition:
                transform 0.28s cubic-bezier(0.3, 0.7, 0.2, 1),
                width 0.28s cubic-bezier(0.3, 0.7, 0.2, 1);
        }
        button {
            position: relative;
            display: flex;
            align-items: center;
            gap: 8px;
            min-height: 44px;
            padding: 0 14px;
            border: 0;
            border-radius: 20px;
            background: transparent;
            color: var(--vem-text-2);
            font: inherit;
            font-size: 14px;
            font-weight: 500;
            white-space: nowrap;
            cursor: pointer;
            -webkit-tap-highlight-color: transparent;
            transition: color 0.2s;
        }
        button:hover {
            color: var(--vem-text);
        }
        button[aria-current="page"] {
            color: var(--vem-accent);
        }
        button:focus-visible {
            outline: 2px solid var(--vem-accent);
            outline-offset: -2px;
        }
        voltems-icon {
            --vem-icon-size: 20px;
        }

        :host([compact]) nav {
            gap: 0;
        }
        :host([compact]) button {
            flex: 1;
            flex-direction: column;
            justify-content: center;
            gap: 2px;
            min-width: 0;
            min-height: 52px;
            padding: 0;
            font-size: 10.5px;
            letter-spacing: -0.01em;
        }
        :host([compact]) .text {
            max-width: 100%;
            overflow: hidden;
            text-overflow: ellipsis;
        }
        @media (prefers-reduced-motion: reduce) {
            .indicator {
                transition: none;
            }
        }
    `;
}

defineOnce("voltems-dock", VoltemsDock);
