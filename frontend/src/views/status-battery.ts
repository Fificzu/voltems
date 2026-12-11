/** Battery card of the Start view: SOC and power on one line, a SOC bar, reserve and time under it.
 * Green of the energy flow (not the battery cyan used elsewhere), chosen 17.11. */
import { mdiBatteryHigh } from "@mdi/js";
import { css, html } from "lit";
import "../components/voltems-card";
import "../components/voltems-icon";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { batteryActivity, batteryEstimate, hoursMinutes } from "../lib/battery";
import { formatPercent, formatPower, MISSING } from "../lib/format";
import { PayloadCard } from "./status-cards";

export class VoltemsBatteryCard extends PayloadCard {
    override render() {
        const { state, battery } = this.payload;
        const activity = state ? batteryActivity(state.battery_power_w) : null;
        const estimate = state
            ? batteryEstimate(
                  state.battery_soc,
                  state.battery_power_w,
                  battery.capacity_kwh,
                  battery.reserve_soc,
              )
            : null;
        const time = estimate ? hoursMinutes(estimate.minutes) : null;
        const soc = state?.battery_soc ?? null;
        const socText = formatPercent(soc, this.locale);
        const pct = soc === null ? 0 : Math.min(100, Math.max(0, soc));
        return html`<voltems-card heading=${t("battery.title")}>
            <div class="head">
                <span class="chip"><voltems-icon .path=${mdiBatteryHigh}></voltems-icon></span>
                <span class="value-sm">${socText}</span>
                <span class="power">
                    <span class="label">${activity ? t(`battery.activity.${activity}`) : t("battery.power")}</span>
                    <span class="strong power-value">${formatPower(state?.battery_power_w, this.locale)}</span>
                </span>
            </div>
            <div class="bar" role="img" aria-label=${t("battery.soc_aria", { soc: socText })}>
                <span class="fill" style=${`width:${pct}%`}></span>
                <span class="tick" style=${`left:${battery.reserve_soc}%`}></span>
            </div>
            <div class="foot label">
                <span
                    >${t("battery.reserve")}
                    <span class="strong-2">${formatPercent(battery.reserve_soc, this.locale)}</span></span
                >
                <span
                    >${estimate ? t(`battery.${estimate.kind}`) : t("battery.estimate")}
                    <span class="strong-2">${time ? t("time.hours_minutes", time) : MISSING}</span></span
                >
            </div>
        </voltems-card>`;
    }

    static override styles = [
        ...PayloadCard.styles,
        css`
            .head {
                display: grid;
                grid-template-columns: auto auto 1fr;
                align-items: center;
                gap: var(--vem-space-3);
                margin-bottom: var(--vem-space-3);
            }
            .chip {
                display: inline-grid;
                place-items: center;
                width: 28px;
                height: 28px;
                border-radius: 8px;
                color: var(--vem-flow-battery);
                background: color-mix(in srgb, var(--vem-flow-battery) 16%, transparent);
                --vem-icon-size: 16px;
            }
            .power {
                display: flex;
                justify-content: flex-end;
                align-items: baseline;
                gap: 6px;
                font-size: 14px;
            }
            .power-value {
                color: var(--vem-flow-battery);
            }
            .strong {
                font-weight: 700;
                font-variant-numeric: tabular-nums;
            }
            .strong-2 {
                color: var(--vem-text);
                font-weight: 600;
                font-variant-numeric: tabular-nums;
            }
            .bar {
                position: relative;
                height: 10px;
                border-radius: 5px;
                background: var(--vem-surface-3);
            }
            .fill {
                position: absolute;
                inset: 0 auto 0 0;
                border-radius: inherit;
                background: var(--vem-flow-battery);
            }
            .tick {
                position: absolute;
                top: -3px;
                bottom: -3px;
                width: 2px;
                margin-left: -1px;
                background: var(--vem-text-2);
                border-radius: 1px;
            }
            .foot {
                display: flex;
                justify-content: space-between;
                gap: var(--vem-space-2);
                margin-top: var(--vem-space-2);
            }
        `,
    ];
}

defineOnce("voltems-battery-card", VoltemsBatteryCard);
