import { css, html, LitElement, nothing } from "lit";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import type { ControlPreview, PlannedCall } from "../types/schedule";

/**
 * Write preview (D-098): every service call a send would make, in order, black on white:
 * entity, before -> after, and the exact HA service with its data.
 */
export class VoltemsWritePreview extends LitElement {
    static override properties = { preview: { attribute: false } };

    declare preview: ControlPreview | undefined;

    constructor() {
        super();
        this.preview = undefined;
    }

    private renderCall(call: PlannedCall) {
        return html`<li>
            <div class="head">
                <span class="order">${call.order}</span>
                <span>${call.field}</span>
            </div>
            <code class="entity">${call.entity_id}: ${call.before} → <strong>${call.after}</strong></code>
            <code class="service">${call.service} ${JSON.stringify(call.data)}</code>
        </li>`;
    }

    private renderGroup(title: string, calls: PlannedCall[], error: string | null) {
        return html`<h4>${title}</h4>
            ${
                error
                    ? html`<p class="note warn">${t("control.preview.error", { error })}</p>`
                    : calls.length
                      ? html`<ol>
                            ${calls.map((c) => this.renderCall(c))}
                        </ol>`
                      : html`<p class="muted">${t("control.preview.none")}</p>`
            }`;
    }

    override render() {
        const p = this.preview;
        if (!p) return nothing;
        return html`${this.renderGroup(t("control.preview.tou"), p.tou.calls, p.tou.error)}
            ${this.renderGroup(
                t("control.preview.runtime", { hour: `${p.runtime.hour}:00` }),
                p.runtime.calls,
                p.runtime.error,
            )}
            <p class="muted small">${t("control.preview.note")}</p>`;
    }

    static override styles = css`
        :host {
            display: block;
            font-size: 13px;
        }
        h4 {
            margin: var(--vem-space-3) 0 var(--vem-space-1);
            font-size: 13px;
            font-weight: 600;
        }
        ol {
            list-style: none;
            margin: 0;
            padding: 0;
        }
        li {
            display: grid;
            gap: 2px;
            padding: var(--vem-space-2) 0;
            border-bottom: 1px solid var(--vem-border);
        }
        li:last-child {
            border-bottom: 0;
        }
        .head {
            display: flex;
            gap: var(--vem-space-2);
            align-items: center;
            font-weight: 600;
        }
        .order {
            min-width: 22px;
            text-align: center;
            border-radius: 999px;
            background: var(--vem-surface-3);
            font-size: 11px;
        }
        code {
            display: block;
            font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
            font-size: 12px;
            word-break: break-all;
        }
        .service {
            color: var(--vem-text-2);
        }
        .muted {
            color: var(--vem-text-2);
        }
        .small {
            font-size: 12px;
        }
        .note.warn {
            color: var(--vem-warning);
        }
    `;
}

defineOnce("voltems-write-preview", VoltemsWritePreview);
