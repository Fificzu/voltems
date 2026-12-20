import { css, html, LitElement } from "lit";
import { defineOnce } from "../define";
import type { HomeAssistant } from "../types/hass";
import type { Slot, TouResponse } from "../types/schedule";
import "./control-card";
import "./schedule-physical";
import "./schedule-snapshots";

/**
 * The "Falownik" tab (D-068): the inverter's six programs against the expected ones, control
 * (D-098) and copies of the inverter settings (D-094). A new copy refreshes control's checklist.
 */
export class VoltemsScheduleInverterTab extends LitElement {
    static override properties = {
        hass: { attribute: false },
        tou: { attribute: false },
        expected: { attribute: false },
        controlEnabled: { type: Boolean },
        locale: {},
        timeZone: { attribute: false },
    };

    declare hass: HomeAssistant | undefined;
    declare tou: TouResponse | undefined;
    declare expected: Slot[] | null;
    declare controlEnabled: boolean;
    declare locale: string | undefined;
    declare timeZone: string | undefined;

    constructor() {
        super();
        this.hass = undefined;
        this.tou = undefined;
        this.expected = null;
        this.controlEnabled = false;
        this.locale = undefined;
        this.timeZone = undefined;
    }

    private refreshControl(): void {
        const card = this.renderRoot.querySelector("voltems-control-card") as
            | (HTMLElement & { refresh(): Promise<void> })
            | null;
        void card?.refresh();
    }

    override render() {
        return html`<div class="stack" @snapshot-saved=${() => this.refreshControl()}>
            <voltems-schedule-physical
                .tou=${this.tou}
                .expected=${this.expected}
                .locale=${this.locale}
                .timeZone=${this.timeZone}
            ></voltems-schedule-physical>
            <voltems-control-card
                .hass=${this.hass}
                .enabled=${this.controlEnabled}
                .timeZone=${this.timeZone}
            ></voltems-control-card>
            <voltems-schedule-snapshots
                .hass=${this.hass}
                .locale=${this.locale}
                .timeZone=${this.timeZone}
            ></voltems-schedule-snapshots>
        </div>`;
    }

    static override styles = css`
        :host {
            display: block;
        }
        .stack {
            display: grid;
            grid-template-columns: minmax(0, 1fr);
            gap: var(--vem-space-3);
        }
    `;
}

defineOnce("voltems-schedule-inverter-tab", VoltemsScheduleInverterTab);
