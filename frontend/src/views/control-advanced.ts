import { css, html, LitElement, nothing } from "lit";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { controls } from "../styles/controls";
import type { ControlPreview } from "../types/schedule";
import "./write-preview";

/**
 * "Zaawansowane" in the instruction window (D-118): the write preview on demand, with a note on
 * what it is. The preview comes from `voltems-control-send` (its `preview-changed`), so the list
 * is always the one the send button would execute.
 */
export class VoltemsControlAdvanced extends LitElement {
    static override properties = {
        preview: { attribute: false },
        open: { state: true },
    };

    declare preview: ControlPreview | undefined;
    declare open: boolean;

    constructor() {
        super();
        this.preview = undefined;
        this.open = false;
    }

    override render() {
        return html`<section>
            <h3>${t("control.advanced.title")}</h3>
            <p class="muted small">${t("control.advanced.note")}</p>
            <button
                type="button"
                class="btn small"
                aria-expanded=${this.open ? "true" : "false"}
                ?disabled=${!this.preview}
                @click=${() => {
                    this.open = !this.open;
                }}
            >
                ${t(this.open ? "control.advanced.hide" : "control.advanced.show")}
            </button>
            ${
                this.open && this.preview
                    ? html`<voltems-write-preview .preview=${this.preview}></voltems-write-preview>`
                    : nothing
            }
        </section>`;
    }

    static override styles = [
        controls,
        css`
            :host {
                display: block;
                font-size: 14px;
            }
            section {
                margin-top: var(--vem-space-4);
            }
            h3 {
                margin: 0 0 var(--vem-space-2);
                font-size: 14px;
                font-weight: 600;
            }
            .small {
                font-size: 13px;
            }
            .muted {
                color: var(--vem-text-2);
            }
            p {
                margin: 0 0 var(--vem-space-2);
            }
            /* Wide screen: a block like the other parts of the instruction. */
            @media (min-width: 870px) {
                section {
                    margin-top: var(--vem-space-3);
                    padding: var(--vem-space-3) var(--vem-space-4);
                    border-radius: var(--vem-radius-inner);
                    background: var(--vem-surface-2);
                    border: 1px solid var(--vem-border);
                }
            }
        `,
    ];
}

defineOnce("voltems-control-advanced", VoltemsControlAdvanced);
