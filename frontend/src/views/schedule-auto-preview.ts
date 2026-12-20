import { css, html, LitElement, nothing } from "lit";
import { defineOnce } from "../define";
import { t } from "../i18n/i18n";
import { formatMoney } from "../lib/format";
import { hourOf } from "../lib/prices";
import { type HourSoc, modeKey, planActionKey, socByHour } from "../lib/schedule";
import { controls } from "../styles/controls";
import type { DraftEstimate, HourSetting, ScheduleView } from "../types/schedule";

const HOURS = 24;

/** `voltems/auto/preview` (D-125). */
export interface AutoPreview {
    status: "ok" | "error" | "auto";
    error?: string;
    computed_at?: string;
    strategy?: string;
    schedule?: HourSetting[];
    merges?: number;
    merge_loss_pln?: number;
    range_count?: number;
    hysteresis_pln?: number;
    estimate?: DraftEstimate | null;
    /** The planner's own hours, before fitting into 6 programs (diagnosis, 18.11). */
    plan_hours?: {
        start: string;
        action: string;
        level: number;
        soc_start: number;
        soc_end: number;
        reason: string;
        fraction: number;
    }[];
}

export interface HourDiff {
    from: number;
    to: number; // exclusive
    draft: HourSetting;
    auto: HourSetting;
}

/** Consecutive hours where AUTO differs from the draft (mode or slot SOC), merged. */
export function previewDiffs(
    draft: readonly HourSetting[],
    auto: readonly HourSetting[],
): HourDiff[] {
    const differs = (h: number) => {
        const d = draft[h];
        const a = auto[h];
        return Boolean(d && a && (d.mode !== a.mode || d.tou_soc !== a.tou_soc));
    };
    const same = (h: number, k: number) =>
        draft[h]?.mode === draft[k]?.mode &&
        draft[h]?.tou_soc === draft[k]?.tou_soc &&
        auto[h]?.mode === auto[k]?.mode &&
        auto[h]?.tou_soc === auto[k]?.tou_soc;
    const out: HourDiff[] = [];
    for (let h = 0; h < HOURS; h++) {
        if (!differs(h)) continue;
        const last = out[out.length - 1];
        if (last && last.to === h && same(last.from, h)) {
            last.to = h + 1;
            continue;
        }
        const d = draft[h];
        const a = auto[h];
        if (d && a) out.push({ from: h, to: h + 1, draft: d, auto: a });
    }
    return out;
}

function hh(h: number): string {
    return `${String(h % 24).padStart(2, "0")}:00`;
}

/** "Ładowanie 100 % · 75 A": the slot as the inverter gets it (grid current when charging). */
export function settingText(h: HourSetting, socStart?: number): string {
    const base = `${t(`schedule.mode_short.${modeKey(h, socStart)}`)} ${h.tou_soc} %`;
    return h.mode === "charge" && h.grid_charge && h.grid_charge_current_a
        ? `${base} · ${Math.round(h.grid_charge_current_a)} A`
        : base;
}

/** "Ładowanie → 68 %": what the planner wanted in the hour, before fitting into 6 programs. */
function plannerText(ph: { action: string; reason?: string; soc_end: number } | undefined): string {
    if (!ph) return "—";
    return `${t(`plan.action.${planActionKey(ph)}`)} → ${Math.round(ph.soc_end)} %`;
}

/** The one line in the draft estimate: AUTO's gain and how it compares with the draft's. */
export interface AutoSummary {
    /** same: the draft is AUTO's plan; no_better: AUTO gains less than the replan threshold. */
    state: "loading" | "error" | "ok" | "same" | "no_better";
    gain?: number;
    diff?: number;
    threshold?: number;
    error?: string;
}

const SETTING_KEYS = [
    "mode",
    "tou_soc",
    "grid_charge",
    "grid_charge_current_a",
    "sell_stop_soc",
    "export_limit_w",
    "min_sell_price",
] as const;

/** The draft holds AUTO's plan (what a send writes is the same). */
export function sameSchedule(a: readonly HourSetting[], b: readonly HourSetting[]): boolean {
    return (
        a.length === b.length &&
        a.every((h, i) => SETTING_KEYS.every((k) => (h[k] ?? null) === (b[i]?.[k] ?? null)))
    );
}

export function previewSummary(
    preview: AutoPreview | undefined,
    draftGain: number | undefined,
    draft?: readonly HourSetting[],
): AutoSummary | undefined {
    if (!preview) return { state: "loading" };
    if (preview.status === "auto") return undefined;
    if (preview.status === "error") return { state: "error", error: preview.error ?? "" };
    if (draft && preview.schedule && sameSchedule(draft, preview.schedule))
        return { state: "same" };
    const gain = preview.estimate?.gain;
    const diff = gain === undefined || draftGain === undefined ? undefined : gain - draftGain;
    // Below AUTO's own replan threshold the difference is noise (D-073): no better plan.
    const threshold = preview.hysteresis_pln ?? DEFAULT_THRESHOLD;
    if (diff !== undefined && diff < threshold) return { state: "no_better", threshold };
    return {
        state: "ok",
        ...(gain === undefined ? {} : { gain }),
        ...(diff === undefined ? {} : { diff }),
    };
}

const DEFAULT_THRESHOLD = 0.2;

/**
 * Details of the AUTO preview in Manual (D-125), shown in a dialog from the draft estimate: the
 * gains, both mode strips, the hours where AUTO differs, and "Load into the draft" (17.11, with a
 * confirmation; fires `auto-load`). Information only until the draft is confirmed and sent.
 */
export class VoltemsScheduleAutoPreview extends LitElement {
    static override properties = {
        preview: { attribute: false },
        view: { attribute: false },
        locale: {},
        timeZone: { attribute: false },
        busy: { type: Boolean },
        confirming: { state: true },
    };

    declare preview: AutoPreview | undefined;
    declare view: ScheduleView | undefined;
    declare locale: string | undefined;
    declare timeZone: string | undefined;
    declare busy: boolean;
    declare confirming: boolean;

    constructor() {
        super();
        this.preview = undefined;
        this.view = undefined;
        this.locale = undefined;
        this.timeZone = undefined;
        this.busy = false;
        this.confirming = false;
    }

    private load(): void {
        this.confirming = false;
        this.dispatchEvent(new CustomEvent("auto-load", { bubbles: true, composed: true }));
    }

    override render() {
        const p = this.preview;
        const v = this.view;
        if (!v || !p || p.status === "auto") return nothing;
        return html`<p class="intro">${t("schedule.preview.intro")}</p>
            ${
                p.status === "error"
                    ? html`<p class="note warn">
                          ${t("schedule.preview.error", { reason: t(`schedule.auto.error.${p.error}`) })}
                      </p>`
                    : html`${this.renderPlan(v, p)} ${this.renderLoad()}`
            }`;
    }

    private renderLoad() {
        if (!this.confirming) {
            return html`<div class="actions">
                <button
                    type="button"
                    class="btn primary"
                    ?disabled=${this.busy}
                    @click=${() => {
                        this.confirming = true;
                    }}
                >
                    ${t("schedule.preview.load")}
                </button>
            </div>`;
        }
        return html`<p class="note warn">${t("schedule.preview.load_confirm")}</p>
            <div class="actions">
                <button
                    type="button"
                    class="btn"
                    @click=${() => {
                        this.confirming = false;
                    }}
                >
                    ${t("schedule.preview.load_cancel")}
                </button>
                <button type="button" class="btn primary" ?disabled=${this.busy} @click=${this.load}>
                    ${t("schedule.preview.load_yes")}
                </button>
            </div>`;
    }

    private renderPlan(v: ScheduleView, p: AutoPreview) {
        const auto = p.schedule ?? [];
        const draftGain = v.estimate?.gain;
        const autoGain = p.estimate?.gain;
        const diff =
            draftGain !== undefined && autoGain !== undefined ? autoGain - draftGain : undefined;
        const diffs = previewDiffs(v.draft, auto);
        const draftSoc = socByHour(v.estimate, this.timeZone);
        const autoSoc = socByHour(p.estimate, this.timeZone);
        const l = this.locale;
        return html`<dl class="compare">
                <dt>
                    ${t("schedule.preview.auto_gain", {
                        strategy: p.strategy ? t(`settings.auto.strategy.${p.strategy}`) : "AUTO",
                    })}
                </dt>
                <dd>${autoGain === undefined ? "—" : formatMoney(autoGain, { locale: l, sign: "both" })}</dd>
                <dt>${t("schedule.preview.draft_gain")}</dt>
                <dd>${draftGain === undefined ? "—" : formatMoney(draftGain, { locale: l, sign: "both" })}</dd>
                <dt class="total">${t("schedule.preview.difference")}</dt>
                <dd class=${`total ${diff === undefined ? "" : diff > 0.005 ? "up" : diff < -0.005 ? "down" : ""}`}>
                    ${diff === undefined ? "—" : formatMoney(diff, { locale: l, sign: "both" })}
                </dd>
            </dl>
            <p class="hint">${t("schedule.preview.gain_hint")}</p>
            ${
                p.merges
                    ? html`<p class="note warn">
                          ${t("schedule.preview.merged", {
                              count: p.merges,
                              loss: formatMoney(p.merge_loss_pln ?? 0, { locale: l, sign: "abs" }),
                          })}
                      </p>`
                    : nothing
            }
            <div class="strips">
                <span class="label">${t("schedule.preview.draft")}</span>
                ${this.strip(v.draft)}
                <span class="label">${t("schedule.preview.auto", { count: p.range_count ?? "—" })}</span>
                ${this.strip(auto)}
            </div>
            ${
                diffs.length
                    ? html`<ul class="diffs">
                          ${diffs.map(
                              (d) => html`<li>
                                  <span class="when">${hh(d.from)}-${hh(d.to)}</span>
                                  <span class="pair">
                                      ${this.chip(d.draft, draftSoc.get(d.from), draftSoc.get(d.to - 1))} →
                                      ${this.chip(d.auto, autoSoc.get(d.from), autoSoc.get(d.to - 1))}
                                  </span>
                              </li>`,
                          )}
                      </ul>`
                    : html`<p class="muted">${t("schedule.preview.same")}</p>`
            }
            ${this.renderHours(v, p, autoSoc)}`;
    }

    /** A slot chip with the SOC the estimate expects at the end ("→ ok. 92 %"). */
    private chip(h: HourSetting, first: HourSoc | undefined, soc: HourSoc | undefined) {
        return html`<span class="slot">
            <span class=${`mode-chip m-${h.mode}`}>${settingText(h, first?.start)}</span>
            ${soc ? html`<span class="end">${t("schedule.preview.reaches", { soc: Math.round(soc.end) })}</span>` : nothing}
        </span>`;
    }

    /** Every AUTO hour from now: slot, grid current, expected SOC; differing hours marked. */
    private renderHours(v: ScheduleView, p: AutoPreview, soc: Map<number, HourSoc>) {
        const auto = p.schedule ?? [];
        const now = new Date().toISOString();
        const first = hourOf(now, this.timeZone);
        const order = Array.from({ length: HOURS }, (_, k) => (first + k) % HOURS);
        const planned = new Map<number, NonNullable<AutoPreview["plan_hours"]>[number]>();
        for (const ph of p.plan_hours ?? []) {
            const hour = hourOf(ph.start, this.timeZone);
            if (!planned.has(hour)) planned.set(hour, ph);
        }
        return html`<h3>${t("schedule.preview.hours")}</h3>
            <table class="hours">
                <thead>
                    <tr>
                        <th>${t("schedule.preview.col_hour")}</th>
                        <th>${t("schedule.preview.col_slot")}</th>
                        <th class="num">${t("schedule.preview.col_soc")}</th>
                        <th class="num">${t("schedule.preview.col_planner")}</th>
                    </tr>
                </thead>
                <tbody>
                    ${order.map((h) => {
                        const a = auto[h];
                        if (!a) return nothing;
                        const d = v.draft[h];
                        const differs = d && (d.mode !== a.mode || d.tou_soc !== a.tou_soc);
                        const s = soc.get(h);
                        return html`<tr class=${differs ? "differs" : ""}>
                            <td class="when">${hh(h)}</td>
                            <td><span class=${`mode-chip m-${a.mode}`}>${settingText(a, s?.start)}</span></td>
                            <td class="num">
                                ${s ? `${Math.round(s.start)} → ${Math.round(s.end)} %` : "—"}
                            </td>
                            <td class="num planner">${plannerText(planned.get(h))}</td>
                        </tr>`;
                    })}
                </tbody>
            </table>
            <p class="hint">${t("schedule.preview.hours_hint")}</p>`;
    }

    private strip(hours: readonly HourSetting[]) {
        return html`<div class="strip" aria-hidden="true">
            ${hours.map((h) => html`<span class=${`cell m-${h.mode}`}></span>`)}
        </div>`;
    }

    static override styles = [
        controls,
        css`
            :host {
                display: block;
            }
            p {
                margin: 0;
            }
            .intro,
            .hint {
                font-size: 13px;
                color: var(--vem-text-2);
            }
            .intro {
                margin-bottom: var(--vem-space-3);
            }
            .hint {
                margin: var(--vem-space-1) 0 var(--vem-space-3);
                font-size: 12px;
                color: var(--vem-text-3);
            }
            .muted {
                font-size: 13px;
                color: var(--vem-text-2);
            }
            .compare {
                display: grid;
                grid-template-columns: 1fr auto;
                gap: 4px var(--vem-space-3);
                margin: 0;
                font-size: 14px;
            }
            .compare dt {
                color: var(--vem-text-2);
            }
            .compare dd {
                margin: 0;
                text-align: right;
                font-weight: 600;
                font-variant-numeric: tabular-nums;
            }
            .compare .total {
                padding-top: 4px;
                border-top: 1px solid var(--vem-border);
                color: var(--vem-text);
                font-weight: 700;
            }
            .compare dd.up {
                color: var(--vem-grid-export);
            }
            .compare dd.down {
                color: var(--vem-grid-import);
            }
            .strips {
                display: grid;
                grid-template-columns: auto minmax(0, 1fr);
                align-items: center;
                gap: 6px var(--vem-space-3);
                margin-bottom: var(--vem-space-3);
            }
            .strips .label {
                font-size: 12px;
                color: var(--vem-text-2);
                white-space: nowrap;
            }
            .strip {
                display: grid;
                grid-template-columns: repeat(24, 1fr);
                height: 12px;
                gap: 1px;
            }
            .cell {
                background: color-mix(in srgb, var(--mode-color) 70%, transparent);
            }
            .cell:first-child {
                border-radius: 4px 0 0 4px;
            }
            .cell:last-child {
                border-radius: 0 4px 4px 0;
            }
            .diffs {
                list-style: none;
                margin: 0;
                padding: 0;
                display: grid;
                gap: 6px;
                font-size: 13px;
            }
            .diffs li {
                display: flex;
                flex-wrap: wrap;
                justify-content: space-between;
                align-items: center;
                gap: 4px var(--vem-space-2);
            }
            .when {
                font-variant-numeric: tabular-nums;
                color: var(--vem-text-2);
            }
            .pair {
                display: inline-flex;
                flex-wrap: wrap;
                align-items: center;
                justify-content: flex-end;
                gap: 4px 6px;
            }
            .slot {
                display: inline-flex;
                align-items: baseline;
                gap: 4px;
            }
            .end {
                font-size: 12px;
                color: var(--vem-text-2);
                white-space: nowrap;
            }
            h3 {
                margin: var(--vem-space-4) 0 var(--vem-space-2);
                font-size: 14px;
                font-weight: 600;
            }
            table.hours {
                width: 100%;
                border-collapse: collapse;
                font-size: 13px;
                font-variant-numeric: tabular-nums;
            }
            table.hours th {
                text-align: left;
                font-size: 12px;
                font-weight: 500;
                color: var(--vem-text-3);
                padding: 0 6px 4px;
            }
            table.hours td {
                padding: 4px 6px;
                border-top: 1px solid var(--vem-border);
            }
            table.hours .num {
                text-align: right;
                white-space: nowrap;
            }
            .planner {
                color: var(--vem-text-2);
            }
            tr.differs td:first-child {
                box-shadow: inset 3px 0 0 var(--vem-accent);
                font-weight: 600;
            }
            .actions {
                display: flex;
                flex-wrap: wrap;
                justify-content: flex-end;
                gap: var(--vem-space-2);
                margin-top: var(--vem-space-4);
            }
        `,
    ];
}

defineOnce("voltems-schedule-auto-preview", VoltemsScheduleAutoPreview);
