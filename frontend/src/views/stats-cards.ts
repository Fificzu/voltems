import {
    mdiBatteryArrowDownOutline,
    mdiBatteryArrowUpOutline,
    mdiHomeLightningBoltOutline,
    mdiScaleBalance,
    mdiSolarPower,
    mdiTransmissionTowerExport,
    mdiTransmissionTowerImport,
} from "@mdi/js";
import { css, html, LitElement, nothing } from "lit";
import "../components/voltems-stat-tile";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { formatEnergy, formatPercent, MISSING } from "../lib/format";
import { formatPln } from "../lib/prices";
import { rowLabel } from "../lib/stats";
import type { StatsBucket, StatsPeriod, StatsTotals } from "../types/payload";

/** "12,34 zł" (sign only for negatives); "—" when unknown. */
export function formatMoney(
    value: number | null | undefined,
    locale?: string,
    signed = false,
): string {
    if (value === null || value === undefined || !Number.isFinite(value)) return MISSING;
    const text = formatPln(Math.abs(value), locale);
    const sign = value < 0 ? "−" : signed && value > 0 ? "+" : "";
    return `${sign}${text} zł`;
}

interface Tile {
    icon: string;
    tone: string;
    value: string;
    label: string;
    hint?: string;
    accent?: boolean;
}

/**
 * KPI tiles of a period (D-079), two rows by topic (17.11): money (balance, sold, bought) and
 * energy (self-consumption, self-sufficiency, charge, discharge). Phone: the balance spans the
 * width, the rest two per row.
 */
export class VoltemsStatsTiles extends LitElement {
    static override properties = { totals: { attribute: false }, locale: {} };

    declare totals: StatsTotals | undefined;
    declare locale: string | undefined;

    constructor() {
        super();
        this.totals = undefined;
        this.locale = undefined;
    }

    private tile(tile: Tile) {
        return html`<voltems-stat-tile
            .icon=${tile.icon}
            .tone=${tile.tone}
            .value=${tile.value}
            .label=${tile.label}
            .hint=${tile.hint ?? ""}
            ?accent=${tile.accent ?? false}
        ></voltems-stat-tile>`;
    }

    override render() {
        const s = this.totals;
        if (!s) return nothing;
        const l = this.locale;
        const pct = (v: number | null) => (v === null ? MISSING : formatPercent(v * 100, l));
        const money: Tile[] = [
            {
                icon: mdiScaleBalance,
                tone: s.balance_pln >= 0 ? "grid_export" : "grid_import",
                value: formatMoney(s.balance_pln, l, true),
                label: t("stats.tiles.balance"),
                hint: t("stats.tiles.balance_hint"),
                accent: true,
            },
            {
                icon: mdiTransmissionTowerExport,
                tone: "grid_export",
                value: formatMoney(s.sold_pln, l),
                label: t("stats.tiles.sold"),
                hint: formatEnergy(s.sold_kwh, l),
            },
            {
                icon: mdiTransmissionTowerImport,
                tone: "grid_import",
                value: formatMoney(s.bought_pln, l),
                label: t("stats.tiles.bought"),
                hint: formatEnergy(s.bought_kwh, l),
            },
        ];
        const energy: Tile[] = [
            {
                icon: mdiSolarPower,
                tone: "pv",
                value: pct(s.self_consumption),
                label: t("stats.tiles.self_consumption"),
                hint: t("stats.tiles.pv", { pv: formatEnergy(s.pv_kwh, l) }),
            },
            {
                icon: mdiHomeLightningBoltOutline,
                tone: "home",
                value: pct(s.self_sufficiency),
                label: t("stats.tiles.self_sufficiency"),
                hint: t("stats.tiles.self_sufficiency_hint"),
            },
            {
                icon: mdiBatteryArrowUpOutline,
                tone: "battery",
                value: formatEnergy(s.charge_kwh, l),
                label: t("stats.tiles.charge"),
            },
            {
                icon: mdiBatteryArrowDownOutline,
                tone: "battery",
                value: formatEnergy(s.discharge_kwh, l),
                label: t("stats.tiles.discharge"),
                ...(s.battery_efficiency === null
                    ? {}
                    : {
                          hint: t("stats.tiles.efficiency", {
                              eff: formatPercent(s.battery_efficiency * 100, l),
                          }),
                      }),
            },
        ];
        return html`<div class="money">${money.map((tile) => this.tile(tile))}</div>
            <div class="energy">${energy.map((tile) => this.tile(tile))}</div>`;
    }

    static override styles = css`
        :host {
            display: grid;
            gap: var(--vem-space-2);
            container-type: inline-size;
        }
        .money,
        .energy {
            display: grid;
            grid-template-columns: repeat(2, minmax(0, 1fr));
            gap: var(--vem-space-2);
        }
        .money > :first-child {
            grid-column: 1 / -1;
        }
        @container (min-width: 640px) {
            .money {
                grid-template-columns: repeat(3, minmax(0, 1fr));
            }
            .money > :first-child {
                grid-column: auto;
            }
            .energy {
                grid-template-columns: repeat(4, minmax(0, 1fr));
            }
        }
    `;
}

defineOnce("voltems-stats-tiles", VoltemsStatsTiles);

/** Buckets as a table: label, sold, bought, balance; tap = `bucket-select`. */
export class VoltemsStatsTable extends LitElement {
    static override properties = {
        buckets: { attribute: false },
        period: {},
        selected: { type: Number },
        timeZone: { attribute: false },
        locale: {},
    };

    declare buckets: StatsBucket[];
    declare period: StatsPeriod;
    declare selected: number;
    declare timeZone: string | undefined;
    declare locale: string | undefined;

    constructor() {
        super();
        this.buckets = [];
        this.period = "day";
        this.selected = -1;
        this.timeZone = undefined;
        this.locale = undefined;
    }

    private select(index: number): void {
        this.dispatchEvent(
            new CustomEvent("bucket-select", { detail: { index }, bubbles: true, composed: true }),
        );
    }

    override render() {
        const l = this.locale;
        return html`<table>
            <thead>
                <tr>
                    <th>${t(`stats.table.when.${this.period}`)}</th>
                    <th class="num">${t("stats.table.sold")}</th>
                    <th class="num">${t("stats.table.bought")}</th>
                    <th class="num">${t("stats.table.balance")}</th>
                </tr>
            </thead>
            <tbody>
                ${this.buckets.map((b, i) => {
                    const empty = b.hours === 0;
                    return html`<tr
                        class=${`${empty ? "empty" : ""} ${i === this.selected ? "selected" : ""}`}
                        tabindex="0"
                        @click=${() => this.select(i)}
                        @keydown=${(e: KeyboardEvent) => {
                            if (e.key === "Enter" || e.key === " ") this.select(i);
                        }}
                    >
                        <td>${rowLabel(b, this.period, this.timeZone)}</td>
                        <td class="num sold">
                            ${empty ? MISSING : formatPln(b.sold_pln, l)}
                            <small>${empty ? "" : formatEnergy(b.sold_kwh, l)}</small>
                        </td>
                        <td class="num bought">
                            ${empty ? MISSING : formatPln(b.bought_pln, l)}
                            <small>${empty ? "" : formatEnergy(b.bought_kwh, l)}</small>
                        </td>
                        <td class=${`num ${b.balance_pln >= 0 ? "pos" : "neg"}`}>
                            ${empty ? MISSING : formatMoney(b.balance_pln, l, true).replace(" zł", "")}
                        </td>
                    </tr>`;
                })}
            </tbody>
        </table>`;
    }

    static override styles = css`
        table {
            width: 100%;
            border-collapse: collapse;
            font-size: 14px;
            font-variant-numeric: tabular-nums;
        }
        th {
            text-align: left;
            font-size: 12px;
            font-weight: 500;
            color: var(--vem-text-3);
            padding: 0 6px 6px;
        }
        td {
            padding: 6px;
            border-top: 1px solid var(--vem-border);
            vertical-align: top;
            white-space: nowrap;
        }
        .num {
            text-align: right;
        }
        small {
            display: block;
            font-size: 11px;
            color: var(--vem-text-3);
        }
        .pos {
            color: var(--vem-grid-export);
        }
        .neg {
            color: var(--vem-grid-import);
        }
        tr.empty td {
            color: var(--vem-text-3);
        }
        tbody tr {
            cursor: pointer;
        }
        tr.selected td {
            background: var(--vem-surface-3);
        }
        tr:focus-visible {
            outline: 2px solid var(--vem-accent);
            outline-offset: -2px;
        }
    `;
}

defineOnce("voltems-stats-table", VoltemsStatsTable);
