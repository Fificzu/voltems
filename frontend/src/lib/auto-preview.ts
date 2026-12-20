/** AUTO preview in Manual (D-125): the backend's answer and what the panel derives from it. */
import { t } from "../i18n/i18n";
import type { DraftEstimate, HourSetting } from "../types/schedule";
import { modeKey, planActionKey } from "./schedule";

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

/** "07:00" of an hour of the day (24 wraps to 00). */
export function hh(h: number): string {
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
export function plannerText(
    ph: { action: string; reason?: string; soc_end: number } | undefined,
): string {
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
