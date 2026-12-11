import { mdiMenu } from "@mdi/js";
import { css, html, LitElement, nothing } from "lit";
import logoDark from "../assets/logo-dark.png?inline";
import logoLight from "../assets/logo-light.png?inline";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import type { VoltemsPayload } from "../types/payload";
import "./voltems-chip";
import type { ChipTone } from "./voltems-chip";
import "./voltems-icon";

const DATA_TONE: Record<string, ChipTone> = {
    ok: "ok",
    stale: "warning",
    data_unavailable: "warning",
    mapping_error: "error",
};

/**
 * Always-visible header (docs/06-ui.md): mode, control and data chips. In narrow layouts HA hides
 * its sidebar, so the header offers the menu button (`hass-toggle-menu`). The data chip fires
 * `show-issues`.
 */
export class VoltemsHeader extends LitElement {
    static override properties = {
        narrow: { type: Boolean },
        heading: {},
        dark: { type: Boolean },
        payload: { attribute: false },
        dev: { type: Boolean },
        stale: { type: Boolean },
        demo: { type: Boolean },
    };

    declare narrow: boolean;
    declare heading: string;
    declare dark: boolean;
    declare payload: VoltemsPayload | undefined;
    declare dev: boolean;
    /** The loaded bundle is older/newer than the backend: the page needs a reload. */
    declare stale: boolean;
    /** Simulator: no HA sidebar to open, a "Demo" chip instead. */
    declare demo: boolean;

    constructor() {
        super();
        this.narrow = false;
        this.demo = false;
        this.heading = "";
        this.dark = true;
        this.payload = undefined;
        this.dev = false;
        this.stale = false;
    }

    private toggleMenu(): void {
        this.dispatchEvent(new Event("hass-toggle-menu", { bubbles: true, composed: true }));
    }

    private showIssues(): void {
        this.dispatchEvent(new CustomEvent("show-issues", { bubbles: true, composed: true }));
    }

    private renderChips() {
        const p = this.payload;
        if (!p) return html`<voltems-chip>${t("header.connecting")}</voltems-chip>`;
        if (!p.configured) {
            return html`<voltems-chip tone="warning">${t("header.not_configured")}</voltems-chip>`;
        }
        // Data first: it is the chip that needs attention when something is wrong.
        return html`
            <voltems-chip interactive tone=${DATA_TONE[p.status] ?? "neutral"} @click=${this.showIssues}>
                ${t(`status.data.${p.status}`)}
            </voltems-chip>
            <voltems-chip tone="accent">${t(`header.mode.${p.mode}`)}</voltems-chip>
            <voltems-chip tone=${p.control_enabled ? "ok" : "neutral"}>
                ${p.control_enabled ? t("header.control.on") : t("header.control.off")}
            </voltems-chip>
        `;
    }

    private renderLogo() {
        return html`<img class="logo" src=${this.dark ? logoDark : logoLight} alt="VoltEMS" />`;
    }

    override render() {
        return html`<header>
            <div class="row">
                ${
                    this.narrow && !this.demo
                        ? html`<button type="button" class="menu" aria-label=${t("panel.menu")} @click=${this.toggleMenu}>
                              <voltems-icon .path=${mdiMenu}></voltems-icon>
                          </button>`
                        : nothing
                }
                <h1>${this.heading}</h1>
                ${this.dev ? html`<voltems-chip tone="warning">${t("panel.dev_mode")}</voltems-chip>` : nothing}
                ${this.demo ? html`<voltems-chip tone="warning">${t("panel.demo")}</voltems-chip>` : nothing}
                ${this.stale ? html`<voltems-chip tone="error">${t("panel.reload_needed")}</voltems-chip>` : nothing}
                ${this.renderLogo()}
            </div>
            <div class="chips">${this.renderChips()}</div>
        </header>`;
    }

    static override styles = css`
        :host {
            display: block;
            position: sticky;
            top: 0;
            z-index: 2;
        }
        header {
            padding: var(--vem-space-2) var(--vem-space-4) var(--vem-space-3);
            background: var(--vem-bg);
            border-bottom: 1px solid var(--vem-border);
        }
        @supports (backdrop-filter: blur(1px)) {
            header {
                background: var(--vem-glass);
                backdrop-filter: blur(16px) saturate(1.2);
            }
        }
        .row {
            display: flex;
            align-items: center;
            gap: var(--vem-space-2);
            min-height: 44px;
        }
        h1 {
            flex: 1;
            margin: 0;
            font-size: 20px;
            font-weight: 600;
        }
        .logo {
            display: block;
            height: 22px;
            width: auto;
            flex: none;
        }
        .menu {
            display: grid;
            place-items: center;
            width: 44px;
            height: 44px;
            margin-left: -10px;
            border: 0;
            border-radius: 50%;
            background: transparent;
            color: inherit;
            cursor: pointer;
        }
        .menu:focus-visible {
            outline: 2px solid var(--vem-accent);
        }
        .chips {
            display: flex;
            gap: 6px;
            overflow-x: auto;
            scrollbar-width: none;
        }
        .chips::-webkit-scrollbar {
            display: none;
        }
    `;
}

defineOnce("voltems-header", VoltemsHeader);
