import { html, LitElement, nothing } from "lit";
import "../components/voltems-overlay";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import type { HomeAssistant } from "../types/hass";
import type { ControlPreview, ScheduleView } from "../types/schedule";
import "./control-advanced";
import "./control-send";
import "./schedule-instruction";

/**
 * "Zatwierdź szkic" (D-058, D-098, D-118): the manual instruction, the exact writes under
 * "Zaawansowane" and "Wyślij do falownika" as the sticky footer. Fires `instruction-closed`;
 * `mark-applied` comes from the instruction. `error` is the failed "Ustawiłem ręcznie".
 */
export class VoltemsScheduleInstructionDialog extends LitElement {
    static override properties = {
        open: { type: Boolean },
        view: { attribute: false },
        hass: { attribute: false },
        locale: {},
        busy: { type: Boolean },
        controlOn: { type: Boolean },
        error: { attribute: false },
        writePreview: { state: true },
    };

    declare open: boolean;
    declare view: ScheduleView | undefined;
    declare hass: HomeAssistant | undefined;
    declare locale: string | undefined;
    declare busy: boolean;
    declare controlOn: boolean;
    declare error: unknown;
    /** Write preview loaded by the send footer, shown under "Zaawansowane" (D-118). */
    declare writePreview: ControlPreview | undefined;

    constructor() {
        super();
        this.open = false;
        this.view = undefined;
        this.hass = undefined;
        this.locale = undefined;
        this.busy = false;
        this.controlOn = false;
        this.error = nothing;
        this.writePreview = undefined;
    }

    override render() {
        return html`<voltems-overlay
            heading=${t("schedule.instruction.title")}
            .open=${this.open}
            @closed=${() =>
                this.dispatchEvent(
                    new CustomEvent("instruction-closed", { bubbles: true, composed: true }),
                )}
        >
            <voltems-schedule-instruction
                .view=${this.view}
                .locale=${this.locale}
                .busy=${this.busy}
                .controlOn=${this.controlOn}
            ></voltems-schedule-instruction>
            ${this.error}
            ${
                this.open
                    ? html`<voltems-control-advanced .preview=${this.writePreview}></voltems-control-advanced>
                          <voltems-control-send
                              slot="footer"
                              .hass=${this.hass}
                              @preview-changed=${(e: CustomEvent<ControlPreview>) => {
                                  this.writePreview = e.detail;
                              }}
                          ></voltems-control-send>`
                    : nothing
            }
        </voltems-overlay>`;
    }
}

defineOnce("voltems-schedule-instruction-dialog", VoltemsScheduleInstructionDialog);
