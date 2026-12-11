/** Cards of the Status view: the shared base and "today" (battery, now, temperatures have own files). */
import {
    mdiBatteryArrowDownOutline,
    mdiBatteryArrowUpOutline,
    mdiHomeOutline,
    mdiSolarPower,
    mdiTransmissionTower,
    mdiTransmissionTowerExport,
} from "@mdi/js";
import { css, html, LitElement, nothing } from "lit";
import "../components/voltems-card";
import "../components/voltems-stat-tile";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { formatEnergy } from "../lib/format";
import { formatPln } from "../lib/prices";
import { shared } from "../styles/tokens";
import type { ConfiguredPayload } from "../types/payload";

export abstract class PayloadCard extends LitElement {
    static override properties = { payload: { attribute: false }, locale: {} };

    declare payload: ConfiguredPayload;
    declare locale: string | undefined;

    static override styles = [
        shared,
        css`
            :host {
                display: block;
            }
            dl {
                display: grid;
                grid-template-columns: auto 1fr;
                gap: 6px var(--vem-space-3);
                margin: 0;
                font-size: 14px;
            }
            dt {
                color: var(--vem-text-2);
            }
            dd {
                margin: 0;
                text-align: right;
                font-variant-numeric: tabular-nums;
                font-weight: 600;
            }
        `,
    ];
}

export class VoltemsTodayCard extends PayloadCard {
    override render() {
        const today = this.payload.today;
        const e = (v: number | null | undefined) => formatEnergy(v, this.locale);
        return html`<voltems-card heading=${t("today.title")}>
            <div class="tiles">
                <voltems-stat-tile tone="pv" .icon=${mdiSolarPower} .value=${e(today?.pv_kwh)} .label=${t("today.pv")}></voltems-stat-tile>
                <voltems-stat-tile tone="home" .icon=${mdiHomeOutline} .value=${e(today?.load_kwh)} .label=${t("today.load")}></voltems-stat-tile>
                <voltems-stat-tile tone="grid_import" .icon=${mdiTransmissionTower} .value=${e(today?.grid_import_kwh)} .label=${t("today.grid_import")}></voltems-stat-tile>
                <voltems-stat-tile tone="grid_export" .icon=${mdiTransmissionTowerExport} .value=${e(today?.grid_export_kwh)} .label=${t("today.grid_export")}></voltems-stat-tile>
                <voltems-stat-tile tone="battery" .icon=${mdiBatteryArrowUpOutline} .value=${e(today?.battery_charge_kwh)} .label=${t("today.battery_charge")}></voltems-stat-tile>
                <voltems-stat-tile tone="battery" .icon=${mdiBatteryArrowDownOutline} .value=${e(today?.battery_discharge_kwh)} .label=${t("today.battery_discharge")}></voltems-stat-tile>
            </div>
            ${this.renderMoney()}
            <p class="label note">${today?.source ? t(`today.note.${today.source}`) : t("today.unavailable")}</p>
        </voltems-card>`;
    }

    private renderMoney() {
        const money = this.payload.prices?.today_money;
        if (!money) return nothing;
        const zl = (v: number) => `≈ ${formatPln(Math.abs(v), this.locale)} zł`;
        const sign = money.balance_pln > 0 ? "+" : money.balance_pln < 0 ? "−" : "";
        return html`<div class="money" aria-label=${t("today.money.title")}>
                <div>
                    <span class="label">${t("today.money.bought")}</span>
                    <span class="value-sm tone-grid_import">${zl(money.bought_pln)}</span>
                </div>
                <div>
                    <span class="label">${t("today.money.sold")}</span>
                    <span class="value-sm tone-grid_export">${zl(money.sold_pln)}</span>
                </div>
                <div>
                    <span class="label">${t("today.money.balance")}</span>
                    <span class="value-sm">≈ ${sign}${formatPln(Math.abs(money.balance_pln), this.locale)} zł</span>
                </div>
            </div>
            <p class="label note">
                ${t(money.complete ? "today.money.note" : "today.money.incomplete")}
            </p>`;
    }

    static override styles = [
        ...PayloadCard.styles,
        css`
            .tiles {
                display: grid;
                grid-template-columns: repeat(2, minmax(0, 1fr));
                gap: var(--vem-space-2);
            }
            @media (min-width: 600px) {
                .tiles {
                    grid-template-columns: repeat(3, minmax(0, 1fr));
                }
            }
            .note {
                margin: var(--vem-space-3) 0 0;
            }
            .money {
                display: grid;
                grid-template-columns: repeat(3, minmax(0, 1fr));
                gap: var(--vem-space-2);
                margin-top: var(--vem-space-3);
                padding: var(--vem-space-3);
                border-radius: var(--vem-radius-inner);
                background: var(--vem-surface-2);
                border: 1px solid var(--vem-border);
            }
            .money > div {
                display: grid;
                gap: 2px;
                min-width: 0;
            }
            .money .value-sm {
                font-size: 16px;
                white-space: nowrap;
            }
        `,
    ];
}

defineOnce("voltems-today-card", VoltemsTodayCard);
