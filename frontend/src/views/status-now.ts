/** "Now" and "Temperatures" cards of the Start view: rows with icon chips, prices as tiles. */
import {
    mdiBatteryHigh,
    mdiCalendarClockOutline,
    mdiCurrentAc,
    mdiCurrentDc,
    mdiEyeOutline,
    mdiRobotOutline,
    mdiShieldCheckOutline,
    mdiTransmissionTower,
    mdiTransmissionTowerExport,
} from "@mdi/js";
import { css, html, nothing, type TemplateResult } from "lit";
import "../components/voltems-card";
import "../components/voltems-icon";
import "../components/voltems-price-gauge";
import { splitUnit } from "../components/voltems-stat-tile";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { formatTemperature } from "../lib/format";
import { dayStats, formatPrice } from "../lib/prices";
import type { PriceRow } from "../types/payload";
import { PayloadCard } from "./status-cards";

interface PriceLine {
    key: "buy" | "sell";
    icon: string;
    tone: "grid_import" | "grid_export";
    label: string;
    value: number | null;
    min: number | null;
    max: number | null;
}

/** Icon in a small rounded chip, as in the rows of both cards. */
function chip(icon: string, tone = ""): TemplateResult {
    return html`<span class=${`chip ${tone ? `tone-${tone}` : ""}`}><voltems-icon .path=${icon}></voltems-icon></span>`;
}

const ROWS = css`
    .rows {
        display: grid;
        grid-template-columns: 28px minmax(0, 1fr) auto;
        align-items: center;
        gap: 6px var(--vem-space-3);
        font-size: 14px;
    }
    .chip {
        display: inline-grid;
        place-items: center;
        width: 28px;
        height: 28px;
        border-radius: 8px;
        background: var(--vem-surface-3);
        color: var(--vem-text-2);
        --vem-icon-size: 16px;
    }
    .chip.tone-battery {
        background: color-mix(in srgb, var(--vem-battery) 16%, transparent);
    }
    .chip.on {
        color: var(--vem-ok);
        background: color-mix(in srgb, var(--vem-ok) 16%, transparent);
    }
    .name {
        color: var(--vem-text-2);
    }
    .val {
        text-align: right;
        font-weight: 600;
        font-variant-numeric: tabular-nums;
        white-space: nowrap;
    }
`;

export class VoltemsNowCard extends PayloadCard {
    static override properties = {
        ...PayloadCard.properties,
        rows: { attribute: false },
    };

    /** Today's priced hours (for the min-max of the gauges); empty until fetched. */
    declare rows: PriceRow[];

    constructor() {
        super();
        this.rows = [];
    }

    private prices(): PriceLine[] | null {
        const now = this.payload.prices?.now;
        if (!now) return null;
        const stats = dayStats(this.rows);
        return [
            {
                key: "buy",
                icon: mdiTransmissionTower,
                tone: "grid_import",
                label: t("prices.tiles.now_buy"),
                value: now.buy_final_pln_kwh,
                min: stats.buyMin?.value ?? null,
                max: stats.buyMax?.value ?? null,
            },
            {
                key: "sell",
                icon: mdiTransmissionTowerExport,
                tone: "grid_export",
                label: t("prices.tiles.now_sell"),
                value: now.sell_final_pln_kwh,
                min: stats.sellMin?.value ?? null,
                max: stats.sellMax?.value ?? null,
            },
        ];
    }

    private gauge(line: PriceLine) {
        return html`<voltems-price-gauge
            .value=${line.value}
            .min=${line.min}
            .max=${line.max}
            .tone=${line.tone}
            .locale=${this.locale}
        ></voltems-price-gauge>`;
    }

    override render() {
        const { mode, control_enabled } = this.payload;
        return html`<voltems-card heading=${t("now.title")}>
            <div class="rows">
                ${chip(mode === "auto" ? mdiRobotOutline : mdiCalendarClockOutline)}
                <span class="name">${t("now.mode_label")}</span>
                <span class="val">${t(`now.mode_short.${mode}`)}</span>
                <span class=${`chip ${control_enabled ? "on" : ""}`}
                    ><voltems-icon .path=${control_enabled ? mdiShieldCheckOutline : mdiEyeOutline}></voltems-icon
                ></span>
                <span class="name">${t("now.control_label")}</span>
                <span class=${`val ${control_enabled ? "ok" : "muted"}`}
                    >${t(`now.control_short.${control_enabled ? "on" : "off"}`)}</span
                >
            </div>
            ${this.renderPrices()}
        </voltems-card>`;
    }

    /** Buy and sell of the current hour as two small tiles, each with its gauge. */
    private renderPrices() {
        const prices = this.prices();
        if (!prices) return html`<p class="label note">${t("now.no_prices")}</p>`;
        return html`<div class="tiles">
            ${prices.map((line) => {
                const [num, unit] = splitUnit(formatPrice(line.value, this.locale));
                return html`<div class="tile">
                    <div class="tile-head">
                        <voltems-icon class=${`tone-${line.tone}`} .path=${line.icon}></voltems-icon>
                        <span class="label">${line.label}</span>
                    </div>
                    <div>
                        <span class=${`value-sm tone-${line.tone}`}>${num}</span>
                        <span class="unit">${unit}</span>
                    </div>
                    ${this.gauge(line)}
                </div>`;
            })}
        </div>`;
    }

    static override styles = [
        ...PayloadCard.styles,
        ROWS,
        css`
            p {
                margin: 0;
            }
            .val.ok {
                color: var(--vem-ok);
            }
            .note {
                margin-top: var(--vem-space-3);
            }
            .tiles {
                display: grid;
                grid-template-columns: repeat(2, minmax(0, 1fr));
                gap: var(--vem-space-2);
                margin-top: var(--vem-space-3);
            }
            .tile {
                display: grid;
                gap: 4px;
                padding: var(--vem-space-3);
                border-radius: var(--vem-radius-inner);
                background: var(--vem-surface-2);
                border: 1px solid var(--vem-border);
                min-width: 0;
            }
            .tile-head {
                display: flex;
                align-items: center;
                gap: 6px;
                --vem-icon-size: 18px;
                min-width: 0;
            }
            .tile-head .label {
                white-space: nowrap;
                overflow: hidden;
                text-overflow: ellipsis;
            }
            .unit {
                font-size: 12px;
                color: var(--vem-text-2);
                margin-left: 2px;
            }
        `,
    ];
}

export class VoltemsTemperaturesCard extends PayloadCard {
    override render() {
        const s = this.payload.state;
        const f = (v: number | null | undefined) => formatTemperature(v, this.locale);
        const items = [
            {
                icon: mdiBatteryHigh,
                tone: "battery",
                label: t("temps.battery"),
                value: f(s?.battery_temperature_c),
            },
            {
                icon: mdiCurrentDc,
                tone: "",
                label: t("temps.inverter_dc"),
                value: f(s?.inverter_temperature_dc_c),
            },
            {
                icon: mdiCurrentAc,
                tone: "",
                label: t("temps.inverter_ac"),
                value: f(s?.inverter_temperature_ac_c),
            },
        ];
        return html`<voltems-card .heading=${t("temps.title")}>
            <div class="rows">
                ${items.map(
                    (i) => html`${chip(i.icon, i.tone)}
                        <span class="name">${i.label}</span>
                        <span class="val">${i.value}</span>`,
                )}
            </div>
            ${s?.fault ? html`<p class="fault">${t("temps.fault", { fault: s.fault })}</p>` : nothing}
        </voltems-card>`;
    }

    static override styles = [
        ...PayloadCard.styles,
        ROWS,
        css`
            .fault {
                color: var(--vem-error);
            }
        `,
    ];
}

defineOnce("voltems-now-card", VoltemsNowCard);
defineOnce("voltems-temperatures-card", VoltemsTemperaturesCard);
