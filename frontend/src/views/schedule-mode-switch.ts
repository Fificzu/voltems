import { css, html, LitElement, nothing } from "lit";
import { live } from "lit/directives/live.js";
import "../components/voltems-overlay";
import "../components/voltems-segmented";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { controls } from "../styles/controls";

export type Mode = "manual" | "auto";

/**
 * Manual / AUTO (D-075). With control on the inverter follows the new mode at once, so a dialog
 * asks first (review 20.12, 1.8). Fires `mode-change` with `{ mode }` once decided; shows
 * `pending` (the mode being set) until the payload reports it and is locked while `busy`.
 */
export class VoltemsScheduleModeSwitch extends LitElement {
    static override properties = {
        mode: {},
        pending: { attribute: false },
        busy: { type: Boolean },
        controlOn: { type: Boolean },
        confirming: { state: true },
    };

    declare mode: Mode;
    declare pending: Mode | undefined;
    declare busy: boolean;
    declare controlOn: boolean;
    /** Mode picked while control is on, waiting for the dialog. */
    declare confirming: Mode | undefined;

    constructor() {
        super();
        this.mode = "manual";
        this.pending = undefined;
        this.busy = false;
        this.controlOn = false;
        this.confirming = undefined;
    }

    private pick(mode: Mode): void {
        if (mode === this.mode) return;
        if (this.controlOn) this.confirming = mode;
        else this.change(mode);
    }

    private change(mode: Mode): void {
        this.confirming = undefined;
        this.dispatchEvent(
            new CustomEvent("mode-change", { detail: { mode }, bubbles: true, composed: true }),
        );
    }

    private renderConfirm() {
        const mode = this.confirming;
        const cancel = () => {
            this.confirming = undefined;
        };
        return html`<voltems-overlay
            variant="modal"
            heading=${mode ? t(`schedule.mode_switch.confirm.title_${mode}`) : ""}
            .open=${mode !== undefined}
            @closed=${cancel}
        >
            ${
                mode
                    ? html`<p class="mode-body">${t(`schedule.mode_switch.confirm.body_${mode}`)}</p>
                          <div class="actions end">
                              <button type="button" class="btn" @click=${cancel}>${t("settings.cancel")}</button>
                              <button
                                  type="button"
                                  class="btn primary"
                                  ?disabled=${this.busy}
                                  @click=${() => this.change(mode)}
                              >
                                  ${t("schedule.mode_switch.confirm.button")}
                              </button>
                          </div>`
                    : nothing
            }
        </voltems-overlay>`;
    }

    override render() {
        return html`<voltems-segmented
                .label=${t("schedule.mode_switch.label")}
                .options=${[
                    { value: "manual", label: t("schedule.mode_switch.manual") },
                    { value: "auto", label: t("schedule.mode_switch.auto") },
                ]}
                .value=${live(this.pending ?? this.mode)}
                .disabled=${this.busy}
                @value-changed=${(e: CustomEvent<{ value: Mode }>) => {
                    e.stopPropagation();
                    this.pick(e.detail.value);
                }}
            ></voltems-segmented>
            ${this.renderConfirm()}`;
    }

    static override styles = [
        controls,
        css`
            :host {
                display: contents;
            }
            .mode-body {
                margin: 0 0 var(--vem-space-4);
                font-size: 14px;
                line-height: 1.5;
            }
        `,
    ];
}

defineOnce("voltems-schedule-mode-switch", VoltemsScheduleModeSwitch);
