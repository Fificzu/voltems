/** "Now" and "Temperatures" cards of the Start view: rows with icon chips, prices as tiles. */
import {
    mdiBatteryHigh,
    mdiCalendarClockOutline,
    mdiCurrentAc,
    mdiCurrentDc,
    mdiEyeOutline,
    mdiRobotOutline,
    mdiScaleBalance,
    mdiShieldCheckOutline,
    mdiSolarPowerVariantOutline,
    mdiTransmissionTower,
    mdiTransmissionTowerExport,
} from "@mdi/js";
import { css, html, nothing, type TemplateResult } from "lit";
import "../components/voltems-card";
import "../components/voltems-icon";
import "../components/voltems-price-gauge";
import { splitUnit } from "../components/voltems-stat-tile";
import { defineOnce } from "../define";
import { t, tOr } from "../i18n/i18n";
import { dateFormat, formatMoney, formatPrice, formatTemperature } from "../lib/format";
import { dayStats } from "../lib/prices";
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

/** "14:05", or "pt 06:00" with the weekday (browser time zone, like the rest of Start). */
function formatTime(iso: string, withDay = false): string {
    const options: Intl.DateTimeFormatOptions = withDay
        ? { weekday: "short", hour: "2-digit", minute: "2-digit" }
        : { hour: "2-digit", minute: "2-digit" };
    return dateFormat(options).format(new Date(iso));
}

/** Icon in a small rounded chip, as in the rows of both cards. */
function chip(icon: string, tone = ""): TemplateResult {
    return html`<span class=${`chip ${tone ? `tone-${tone}` : ""}`}><voltems-icon .path=${icon}></voltems-icon></span>`;
}

/** One row: chip, label, value and an optional detail line under the value. */
function row(
    icon: TemplateResult,
    name: string,
    value: string,
    valueClass = "",
    detail: string | null = null,
): TemplateResult {
    return html`<div class="row">
        ${icon}
        <span class="name">${name}</span>
        <span class=${`val ${valueClass}`}>${value}</span>
        ${detail ? html`<span class="detail">${detail}</span>` : nothing}
    </div>`;
}

const ROWS = css`
    .rows {
        display: grid;
        gap: 6px;
        font-size: 14px;
    }
    /* Each row sizes on its own: a long value never squeezes the labels of the other rows. */
    .row {
        display: grid;
        grid-template-columns: 28px auto minmax(min-content, 1fr);
        align-items: center;
        gap: 2px var(--vem-space-3);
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
    .detail {
        grid-column: 2 / -1;
        text-align: right;
        font-size: 12px;
        color: var(--vem-text-2);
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

    /** "Falownik": what VoltEMS can confirm, not just the switch (docs/12 pt 1). */
    private execution(): {
        text: string;
        tone: string;
        detail: string;
        note: string | null;
    } | null {
        const exec = this.payload.execution;
        if (!exec) return null;
        const time = exec.read_at ? formatTime(exec.read_at) : null;
        const details: string[] = [];
        let text: string;
        let tone = "muted";
        if (exec.state === "active") {
            text = exec.work_mode
                ? tOr(`schedule.work_mode.${exec.work_mode}`, "now.exec.active_unknown")
                : t("now.exec.active_unknown");
            details.push(t(`now.tou.${exec.tou}`));
            tone = exec.tou === "in_sync" ? "ok" : "warn";
        } else if (exec.state === "held") {
            text = t("now.exec.held");
            details.push(exec.held.map((h) => tOr(`now.held.${h}`, "now.held.unknown")).join(", "));
            tone = "warn";
        } else {
            text = t(`now.exec.${exec.state}`);
        }
        if (time) details.push(t("now.read_at", { time }));
        let note: string | null = null;
        if (exec.auto_pending && this.payload.mode === "auto" && exec.state !== "off") {
            const why = tOr(
                `now.auto_decision.${exec.auto_decision ?? "unknown"}`,
                "now.auto_decision.unknown",
            );
            note = t("now.auto_pending", { why });
        }
        return { text, tone, detail: details.join(" · "), note };
    }

    /** AUTO's plan against plain self-use, when AUTO runs (20.12 review). */
    private vsBaseline(): TemplateResult | typeof nothing {
        const auto = this.payload.auto;
        const value = auto?.vs_baseline_pln;
        if (this.payload.mode !== "auto" || value == null || !auto?.horizon_end) return nothing;
        const end = formatTime(auto.horizon_end, true);
        return row(
            chip(mdiScaleBalance),
            t("now.vs_baseline_label"),
            formatMoney(value, { locale: this.locale, sign: "both" }),
            value > 0 ? "ok" : "",
            t("now.vs_baseline_until", { end }),
        );
    }

    override render() {
        const { mode, control_enabled } = this.payload;
        const exec = this.execution();
        const controlChip = html`<span class=${`chip ${control_enabled ? "on" : ""}`}
            ><voltems-icon .path=${control_enabled ? mdiShieldCheckOutline : mdiEyeOutline}></voltems-icon
        ></span>`;
        return html`<voltems-card heading=${t("now.title")}>
            <div class="rows">
                ${row(
                    chip(mode === "auto" ? mdiRobotOutline : mdiCalendarClockOutline),
                    t("now.mode_label"),
                    t(`now.mode_short.${mode}`),
                )}
                ${row(
                    controlChip,
                    t("now.control_label"),
                    t(`now.control_short.${control_enabled ? "on" : "off"}`),
                    control_enabled ? "ok" : "muted",
                )}
                ${
                    exec
                        ? row(
                              chip(mdiSolarPowerVariantOutline),
                              t("now.inverter_label"),
                              exec.text,
                              `wrap ${exec.tone}`,
                              exec.detail || null,
                          )
                        : nothing
                }
                ${this.vsBaseline()}
            </div>
            ${exec?.note ? html`<p class="label note">${exec.note}</p>` : nothing}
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
            .val.warn {
                color: var(--vem-warning);
            }
            /* "czeka na pierwszą wysyłkę" wraps instead of overflowing at 320 px. */
            .val.wrap {
                white-space: normal;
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
                ${items.map((i) => row(chip(i.icon, i.tone), i.label, i.value))}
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
