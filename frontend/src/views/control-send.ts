import { css, html, LitElement, nothing } from "lit";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { controls } from "../styles/controls";
import type { HomeAssistant } from "../types/hass";
import type { ControlPreview, ControlSendResult } from "../types/schedule";

/** Blocking reasons as text; unknown codes are shown raw. */
export function blockerText(code: string): string {
    const key = `control.blocked.${code}`;
    const text = t(key);
    return text === key ? code : text;
}

/** What to do about a failed send, for the reasons that have advice (D-128). */
export function failureHint(reason: string | null | undefined): string | null {
    if (!reason) return null;
    const key = `control.send.hint.${reason}`;
    const text = t(key);
    return text === key ? null : text;
}

/**
 * "Wyślij do falownika" (D-098): what a send would change, why it is blocked, the send itself,
 * as the sticky footer of the instruction window (D-118). The exact service calls are in
 * `voltems-control-advanced`; every loaded preview is announced with `preview-changed`.
 */
export class VoltemsControlSend extends LitElement {
    static override properties = {
        hass: { attribute: false },
        preview: { state: true },
        busy: { state: true },
        sending: { state: true },
        result: { state: true },
        failed: { state: true },
    };

    declare hass: HomeAssistant | undefined;
    declare preview: ControlPreview | undefined;
    declare busy: boolean;
    declare sending: boolean;
    declare result: ControlSendResult | undefined;
    declare failed: boolean;

    constructor() {
        super();
        this.hass = undefined;
        this.preview = undefined;
        this.busy = false;
        this.sending = false;
        this.result = undefined;
        this.failed = false;
    }

    override connectedCallback(): void {
        super.connectedCallback();
        this.preview = undefined;
        this.result = undefined;
    }

    protected override updated(): void {
        if (this.hass && this.preview === undefined && !this.busy) void this.load();
    }

    private async load(): Promise<void> {
        const hass = this.hass;
        if (!hass) return;
        this.busy = true;
        try {
            this.preview = await hass.connection.sendMessagePromise<ControlPreview>({
                type: "voltems/control/preview",
            });
            this.dispatchEvent(
                new CustomEvent("preview-changed", {
                    detail: this.preview,
                    bubbles: true,
                    composed: true,
                }),
            );
            this.failed = false;
        } catch (err) {
            console.error("[voltems] write preview failed", err);
            this.failed = true;
        } finally {
            this.busy = false;
        }
    }

    /** Readable outcome of a send (D-103): each part, its writes and why it failed. */
    private renderResult(r: ControlSendResult) {
        if (r.status === "blocked") {
            const reasons = (r.blocked ?? []).map(blockerText).join(" ");
            return html`<p class="note warn">${t("control.send.result_blocked", { reasons })}</p>`;
        }
        const part = (
            status: string | undefined,
            written: number | undefined,
            reason?: string | null,
        ) =>
            status
                ? t(`control.status.${status}`, { written: written ?? 0, reason: reason ?? "" })
                : null;
        const tou = part(r.tou, r.tou_written, r.tou_reason);
        const hint = failureHint(r.tou_reason);
        const runtime = part(r.runtime, r.runtime_written, r.runtime_reason);
        const bad = [r.tou, r.runtime].some(
            (s) => s && !["committed", "applied", "nothing_to_do"].includes(s),
        );
        return html`<div class="note ${bad ? "warn" : "ok"}" role="status">
            ${tou ? html`<div>${t("control.send.result_tou", { status: tou })}</div>` : nothing}
            ${hint ? html`<div>${hint}</div>` : nothing}
            ${runtime ? html`<div>${t("control.send.result_runtime", { status: runtime })}</div>` : nothing}
        </div>`;
    }

    private async send(): Promise<void> {
        const hass = this.hass;
        if (!hass) return;
        this.result = undefined;
        this.sending = true;
        this.busy = true;
        try {
            this.result = await hass.connection.sendMessagePromise<ControlSendResult>({
                type: "voltems/control/send",
            });
        } catch (err) {
            console.error("[voltems] send failed", err);
            this.failed = true;
        } finally {
            this.busy = false;
            this.sending = false;
        }
        await this.load();
    }

    private renderInfo(p: ControlPreview | undefined, count: number) {
        if (!p) return html`<p class="muted">${t("schedule.loading")}</p>`;
        return html`<p>
                ${t("control.send.summary", {
                    count,
                    tou: p.tou.calls.length,
                    runtime: p.runtime.calls.length,
                })}
            </p>
            ${
                p.blocked.length
                    ? html`<ul class="blocked">
                          ${p.blocked.map((b) => html`<li>${blockerText(b)}</li>`)}
                      </ul>`
                    : nothing
            }
            ${p.enabled && !p.armed ? html`<p class="note">${t("control.send.first_send")}</p>` : nothing}
            ${this.sending ? html`<p class="note progress" role="status">${t("control.send.progress")}</p>` : nothing}
            ${this.result ? this.renderResult(this.result) : nothing}`;
    }

    override render() {
        const p = this.preview;
        const count = p ? p.tou.calls.length + p.runtime.calls.length : 0;
        return html`<div class="box">
            <div class="info">
                <h3>${t("control.send.title")}</h3>
                ${this.failed ? html`<p class="note error" role="alert">${t("schedule.error")}</p>` : nothing}
                ${this.renderInfo(p, count)}
            </div>
            <div class="actions">
                <button
                    type="button"
                    class="btn primary"
                    ?disabled=${this.busy || !p || p.blocked.length > 0 || count === 0}
                    @click=${() => void this.send()}
                >
                    ${t("control.send.button")}
                </button>
            </div>
        </div>`;
    }

    static override styles = [
        controls,
        css`
            :host {
                display: block;
                font-size: 14px;
            }
            .box {
                margin-top: var(--vem-space-4);
                padding-top: var(--vem-space-3);
                border-top: 1px solid var(--vem-border);
            }
            h3 {
                margin: 0 0 var(--vem-space-2);
                font-size: 14px;
                font-weight: 600;
            }
            p {
                margin: var(--vem-space-2) 0;
            }
            .muted {
                color: var(--vem-text-2);
            }
            .blocked {
                margin: var(--vem-space-2) 0;
                padding-left: var(--vem-space-4);
                color: var(--vem-warning);
                font-size: 13px;
            }
            .actions {
                display: grid;
                justify-items: start;
                gap: var(--vem-space-2);
            }
            .actions .btn.primary {
                width: 100%;
            }
            /* Wide screen: the sticky footer of the window, the button on the right. */
            @media (min-width: 870px) {
                .box {
                    display: flex;
                    align-items: center;
                    gap: var(--vem-space-4);
                    margin: 0;
                    padding: 0;
                    border: 0;
                }
                .info {
                    flex: 1;
                    min-width: 0;
                }
                .info > :last-child {
                    margin-bottom: 0;
                }
                h3 {
                    margin-bottom: var(--vem-space-1);
                }
                p {
                    margin: var(--vem-space-1) 0;
                }
                .actions .btn.primary {
                    width: auto;
                    min-width: 220px;
                }
            }
            .note.ok {
                color: var(--vem-accent);
            }
            .note.warn {
                color: var(--vem-warning);
            }
            .progress {
                color: var(--vem-text-2);
            }
        `,
    ];
}

defineOnce("voltems-control-send", VoltemsControlSend);
