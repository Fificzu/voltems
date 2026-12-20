import { css, html, LitElement, nothing } from "lit";
import "../components/voltems-card";
import "../components/voltems-overlay";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { blockerText, sendOutcome } from "../lib/control-text";
import { controls } from "../styles/controls";
import type { HomeAssistant } from "../types/hass";
import type {
    ControlDisableResponse,
    ControlEnableResponse,
    ControlPreview,
    ControlSendResult,
} from "../types/schedule";
import "./control-checklist";
import "./control-probe";
import "./write-preview";

type Message = { type: string; [k: string]: unknown };

/** A command's answer, or why there is none (the websocket failed): never a silent undefined. */
export type Outcome<T> = { ok: true; value: T } | { ok: false; error: string };

/**
 * Inverter control (D-098, D-105): state; while off, the checklist, and "Włącz sterowanie" only
 * once every item is met (the backend refuses with the same items); switching off with the
 * choice of the safe profile, whose exact writes can be previewed.
 */
export class VoltemsControlCard extends LitElement {
    static override properties = {
        hass: { attribute: false },
        enabled: { type: Boolean },
        timeZone: { type: String },
        ready: { state: true },
        unlocked: { state: true },
        blocked: { state: true },
        disableOpen: { state: true },
        safeProfile: { state: true },
        safePreview: { state: true },
        busy: { state: true },
        enableError: { state: true },
        disableError: { state: true },
        safeFailed: { state: true },
    };

    declare hass: HomeAssistant | undefined;
    declare enabled: boolean;
    declare timeZone: string | undefined;
    declare ready: boolean;
    declare unlocked: boolean;
    declare blocked: string[] | undefined;
    declare disableOpen: boolean;
    declare safeProfile: boolean;
    declare safePreview: ControlPreview | undefined;
    declare busy: boolean;
    /** The last "Włącz sterowanie" got no answer. */
    declare enableError: boolean;
    /** The last "Wyłącz" got no answer: the dialog stays open for a retry. */
    declare disableError: boolean;
    /** Control went off, but the safe profile was not loaded: why, shown in the dialog. */
    declare safeFailed: ControlSendResult | undefined;

    constructor() {
        super();
        this.hass = undefined;
        this.enabled = false;
        this.timeZone = undefined;
        this.ready = false;
        this.unlocked = false;
        this.blocked = undefined;
        this.disableOpen = false;
        this.safeProfile = true;
        this.safePreview = undefined;
        this.busy = false;
        this.enableError = false;
        this.disableError = false;
        this.safeFailed = undefined;
    }

    private async message<T>(msg: Message): Promise<Outcome<T>> {
        const hass = this.hass;
        if (!hass) return { ok: false, error: "no_connection" };
        this.busy = true;
        try {
            return { ok: true, value: await hass.connection.sendMessagePromise<T>(msg) };
        } catch (err) {
            console.error("[voltems] control command failed", msg.type, err);
            const code = (err as { code?: unknown } | null)?.code;
            return { ok: false, error: typeof code === "string" ? code : "request_failed" };
        } finally {
            this.busy = false;
        }
    }

    /** Reload the checklist now (e.g. after a copy of the inverter settings was saved). */
    async refresh(): Promise<void> {
        await this.updateComplete;
        const list = this.renderRoot.querySelector("voltems-control-checklist") as
            | (HTMLElement & { load(): Promise<void> })
            | null;
        await list?.load();
    }

    private async enable(): Promise<void> {
        const result = await this.message<ControlEnableResponse>({
            type: "voltems/control/enable",
        });
        this.enableError = !result.ok;
        this.blocked = result.ok ? result.value.blocked : undefined;
    }

    private async openDisable(): Promise<void> {
        this.disableOpen = true;
        this.disableError = false;
        this.safeFailed = undefined;
        const preview = await this.message<ControlPreview>({
            type: "voltems/control/preview",
            kind: "safe",
        });
        // Without the preview the dialog just has no "show the writes" part.
        this.safePreview = preview.ok ? preview.value : undefined;
    }

    /**
     * Switching off always succeeds on the backend. No answer keeps the dialog for a retry; a
     * safe profile that was not loaded keeps it open to say so (control is off anyway).
     */
    private async disable(): Promise<void> {
        const safe = this.safeProfile;
        const answer = await this.message<ControlDisableResponse>({
            type: "voltems/control/disable",
            safe_profile: safe,
        });
        this.disableError = !answer.ok;
        if (!answer.ok) return;
        const result = answer.value.result;
        if (safe && result?.ok === false) {
            this.safeFailed = result;
            return;
        }
        this.disableOpen = false;
    }

    private closeDisable(): void {
        this.disableOpen = false;
        this.disableError = false;
        this.safeFailed = undefined;
    }

    private renderSafeFailed(result: ControlSendResult) {
        const o = sendOutcome(result);
        return html`<div class="note warn" role="alert">
                <p class="lead">${t("control.disable.safe_failed")}</p>
                ${[o.blocked, o.tou, o.hint, o.runtime].map((line) =>
                    line ? html`<div>${line}</div>` : nothing,
                )}
            </div>
            <div class="actions end">
                <button type="button" class="btn primary" @click=${() => this.closeDisable()}>
                    ${t("control.disable.close")}
                </button>
            </div>`;
    }

    private renderDisable() {
        return html`<voltems-overlay
            variant="modal"
            heading=${t("control.disable.title")}
            .open=${this.disableOpen}
            @closed=${() => this.closeDisable()}
        >
            ${this.safeFailed ? this.renderSafeFailed(this.safeFailed) : this.renderChoice()}
        </voltems-overlay>`;
    }

    private renderChoice() {
        return html`<label class="choice">
                <input
                    type="radio"
                    name="off"
                    .checked=${this.safeProfile}
                    @change=${() => {
                        this.safeProfile = true;
                    }}
                />
                <span
                    ><strong>${t("control.disable.safe")}</strong>
                    <span class="hint">${t("control.disable.safe_hint")}</span></span
                >
            </label>
            <label class="choice">
                <input
                    type="radio"
                    name="off"
                    .checked=${!this.safeProfile}
                    @change=${() => {
                        this.safeProfile = false;
                    }}
                />
                <span
                    ><strong>${t("control.disable.keep")}</strong>
                    <span class="hint">${t("control.disable.keep_hint")}</span></span
                >
            </label>
            ${
                this.safeProfile && this.safePreview
                    ? html`<details>
                          <summary>${t("control.send.show_preview")}</summary>
                          <voltems-write-preview .preview=${this.safePreview}></voltems-write-preview>
                      </details>`
                    : nothing
            }
            ${
                this.disableError
                    ? html`<p class="note error" role="alert">${t("control.error.disable")}</p>`
                    : nothing
            }
            <div class="actions end">
                <button type="button" class="btn" @click=${() => this.closeDisable()}>
                    ${t("settings.cancel")}
                </button>
                <button type="button" class="btn primary" ?disabled=${this.busy} @click=${() => void this.disable()}>
                    ${t(this.disableError ? "common.retry" : "control.disable.confirm")}
                </button>
            </div>`;
    }

    override render() {
        return html`<voltems-card heading=${t("control.title")}>
            <span slot="action" class=${this.enabled ? "on" : "off"}>
                ${t(this.enabled ? "control.state_on" : "control.state_off")}
            </span>
            <p class="small muted">${t("control.intro")}</p>
            ${
                this.enableError
                    ? html`<p class="note error" role="alert">${t("control.error.enable")}</p>`
                    : nothing
            }
            ${
                this.blocked?.length
                    ? html`<p class="small">${t("control.enable_refused")}</p>
                          <ul class="blocked">
                              ${this.blocked.map((b) => html`<li>${blockerText(b)}</li>`)}
                          </ul>`
                    : nothing
            }
            ${
                this.enabled
                    ? html`<p class="small muted">${t("control.armed_hint")}</p>`
                    : html`<voltems-control-checklist
                          .hass=${this.hass}
                          .timeZone=${this.timeZone}
                          @checklist=${(e: CustomEvent<{ ready: boolean; unlocked: boolean }>) => {
                              this.ready = e.detail.ready;
                              this.unlocked = e.detail.unlocked;
                          }}
                      ></voltems-control-checklist>`
            }
            <div class="actions end">
                ${
                    this.enabled
                        ? html`<button type="button" class="btn" ?disabled=${this.busy} @click=${() => void this.openDisable()}>
                              ${t("control.disable.button")}
                          </button>`
                        : html`<button
                              type="button"
                              class="btn primary stacked"
                              ?disabled=${this.busy || !this.ready}
                              @click=${() => void this.enable()}
                          >
                              ${t("control.enable")}${
                                  this.unlocked
                                      ? nothing
                                      : html`<span class="suffix">${t("control.enable_locked")}</span>`
                              }
                          </button>`
                }
            </div>
            ${
                !this.enabled && this.unlocked && !this.ready
                    ? html`<p class="small muted end">${t("control.enable_not_ready")}</p>`
                    : nothing
            }
            <voltems-control-probe .hass=${this.hass} .timeZone=${this.timeZone}></voltems-control-probe>
            ${this.renderDisable()}
        </voltems-card>`;
    }

    static override styles = [
        controls,
        css`
            :host {
                display: block;
                font-size: 14px;
            }
            .small {
                font-size: 13px;
            }
            .muted {
                color: var(--vem-text-2);
            }
            .on {
                color: var(--vem-accent);
                font-size: 13px;
            }
            .off {
                color: var(--vem-text-2);
                font-size: 13px;
            }
            .blocked {
                margin: var(--vem-space-2) 0;
                padding-left: var(--vem-space-4);
                color: var(--vem-warning);
                font-size: 13px;
            }
            .actions {
                margin-top: var(--vem-space-3);
            }
            .btn.stacked {
                flex-direction: column;
                gap: 0;
                padding-block: var(--vem-space-1);
            }
            .suffix {
                display: block;
                font-size: 11px;
                font-weight: 400;
                opacity: 0.85;
            }
            p.end {
                text-align: right;
            }
            .choice {
                display: flex;
                gap: var(--vem-space-2);
                align-items: flex-start;
                padding: var(--vem-space-2) 0;
            }
            .choice .hint {
                display: block;
                font-size: 12px;
                color: var(--vem-text-2);
            }
            details {
                margin-top: var(--vem-space-2);
            }
            .note .lead {
                margin: 0 0 var(--vem-space-1);
                color: var(--vem-text);
                font-weight: 600;
            }
            summary {
                cursor: pointer;
                color: var(--vem-accent);
            }
        `,
    ];
}

defineOnce("voltems-control-card", VoltemsControlCard);
