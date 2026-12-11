import { css, html, LitElement, nothing } from "lit";
import "../components/voltems-card";
import "../components/voltems-energy-flow";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import type { HomeAssistant } from "../types/hass";
import type { PriceRow, PricesResponse, VoltemsPayload } from "../types/payload";
import "./status-battery";
import "./status-cards";
import "./status-now";

/** Start screen: energy flow (hero); now, temperatures, battery beside it; today (docs/06-ui.md). */
export class VoltemsViewStatus extends LitElement {
    static override properties = {
        hass: { attribute: false },
        payload: { attribute: false },
        locale: {},
        priceRows: { state: true },
    };

    declare hass: HomeAssistant | undefined;
    declare payload: VoltemsPayload | undefined;
    declare locale: string | undefined;
    /** Today's priced hours, for the min-max of the price gauges in "Now". */
    declare priceRows: PriceRow[];
    private fetchedKey = "";

    constructor() {
        super();
        this.hass = undefined;
        this.payload = undefined;
        this.locale = undefined;
        this.priceRows = [];
    }

    protected override updated(): void {
        const p = this.payload;
        if (!this.hass || !p?.configured || !p.prices?.now) return;
        // Refetch on new prices (revision) or a new hour; a new day comes with a new hour.
        const key = `${p.prices.revision}|${p.prices.now.start}`;
        if (key === this.fetchedKey) return;
        this.fetchedKey = key;
        void this.fetchPrices();
    }

    private async fetchPrices(): Promise<void> {
        const hass = this.hass;
        if (!hass) return;
        try {
            const data = await hass.connection.sendMessagePromise<PricesResponse>({
                type: "voltems/prices/get",
                day: "today",
            });
            this.priceRows = data.rows;
        } catch (err) {
            // The gauges just stay hidden; the prices themselves come with the payload.
            console.error("[voltems] prices/get failed", err);
        }
    }

    override render() {
        const p = this.payload;
        if (!p) {
            return html`<voltems-card><p class="center">${t("status.connecting")}</p></voltems-card>`;
        }
        if (!p.configured) {
            return html`<voltems-card heading=${t("status.not_configured.title")}>
                <p>${t("status.not_configured.body")}</p>
            </voltems-card>`;
        }
        return html`
            ${
                p.status === "ok"
                    ? nothing
                    : html`<div class=${`banner ${p.status}`} role="status">${t(`status.banner.${p.status}`)}</div>`
            }
            <div class="grid">
                <voltems-card hero class="flow">
                    <voltems-energy-flow .state=${p.state} .locale=${this.locale}></voltems-energy-flow>
                </voltems-card>
                <div class="side">
                    <voltems-now-card
                        class="now"
                        .payload=${p}
                        .locale=${this.locale}
                        .rows=${this.priceRows}
                    ></voltems-now-card>
                    <voltems-temperatures-card
                        class="temps"
                        .payload=${p}
                        .locale=${this.locale}
                    ></voltems-temperatures-card>
                    <voltems-battery-card class="battery" .payload=${p} .locale=${this.locale}></voltems-battery-card>
                </div>
                <voltems-today-card class="today" .payload=${p} .locale=${this.locale}></voltems-today-card>
            </div>
        `;
    }

    static override styles = css`
        :host {
            display: block;
        }
        .grid {
            display: grid;
            gap: var(--vem-space-3);
        }
        /* Phone: one column, the side stack dissolves: now, today, battery, temperatures
           (the battery right under the flow repeated what the flow shows). */
        .side {
            display: contents;
        }
        .now {
            order: 1;
        }
        .today {
            order: 2;
        }
        .battery {
            order: 3;
        }
        .temps {
            order: 4;
        }
        @media (min-width: 870px) {
            .grid {
                grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr);
                align-items: start;
            }
            .side {
                display: grid;
                gap: var(--vem-space-3);
                order: 1;
            }
            /* Desktop: the column keeps the DOM order (now, temperatures, battery). */
            .side > * {
                order: 0;
            }
            /* The flow card stretches to the height of the column beside it. */
            .flow {
                align-self: stretch;
            }
            .today {
                grid-column: 1 / -1;
            }
        }
        .banner {
            margin-bottom: var(--vem-space-3);
            padding: var(--vem-space-3) var(--vem-space-4);
            border-radius: var(--vem-radius-inner);
            font-size: 14px;
            border: 1px solid var(--vem-border);
            background: var(--vem-surface-2);
            border-left: 4px solid var(--vem-warning);
        }
        .banner.mapping_error {
            border-left-color: var(--vem-error);
        }
        .center {
            text-align: center;
            color: var(--vem-text-2);
        }
    `;
}

defineOnce("voltems-view-status", VoltemsViewStatus);
