/** Payloads of the log, AUTO, notifications and backups (websocket_admin.py, websocket_schedule.py). */
import type { AuditEventPayload, ScheduleView } from "./schedule";

export type Strategy = "safety" | "balanced" | "max_profit";
/** Selling grid energy too (D-088). */
export type ArbitrageMode = "off" | "single" | "full";
export type PlanAction = "self_use" | "hold" | "grid_charge" | "battery_sell";

export interface AutoSettings {
    strategy: Strategy;
    arbitrage: ArbitrageMode;
    hysteresis_pln: number;
    /** Cheap-day reserve (D-086). */
    reserve_enabled: boolean;
    reserve_soc: number;
    /** 0 = from midnight; later = PV may fill it by then. */
    reserve_ready_hour: number;
    /** Storm / blackout reserve (D-146): while this on/off entity is on, every hour keeps it. */
    storm_entity: string | null;
    storm_reserve_soc: number;
    /** AUTO keeps the Sell profile's price threshold too (D-165); absent before 20.12. */
    sell_threshold?: boolean;
    /** Periodic full charge (D-168); absent before 1.1.0. */
    full_enabled?: boolean;
    full_days?: number;
    full_hours?: number;
}

/** Where the periodic full charge stands with the saved settings (D-168). */
export interface FullChargeStatus {
    /** End of the last full charge that was long enough; null = none in the history. */
    last_full: string | null;
    due: string | null;
    overdue: boolean;
    /** Hours the battery has been full now (0 = not full). */
    progress_h: number;
}

/** An on/off entity offered for the storm reserve (`voltems/auto/storm_candidates`). */
export interface StormCandidate {
    entity_id: string;
    name: string;
    /** Looks like a weather alert by its name; listed first (D-146). */
    suggested: boolean;
}

export interface PlannedHour {
    start: string;
    action: PlanAction;
    level: number;
    soc_start: number;
    soc_end: number;
    /** SOC the inverter follows under the fitted six programs (D-152); absent in older plans. */
    fitted_soc_start?: number;
    fitted_soc_end?: number;
    buy: number;
    sell: number | null;
    sell_estimated: boolean;
    pv: number;
    load: number;
    grid_import: number;
    grid_export: number;
    cost: number;
    reason: string;
    reason_params: Record<string, number | string | null>;
}

export interface AutoPlan {
    created: string;
    strategy: Strategy;
    /** A boolean in plans adopted before D-088. */
    arbitrage: ArbitrageMode | boolean;
    cost: number;
    terminal_value: number;
    notes: string[];
    merges: number;
    loss_pln: number;
    reason: string;
    gain_pln: number | null;
    /** End of the planned horizon (absent in plans adopted before 20.12). */
    horizon_end?: string | null;
    /** The fitted schedule and plain self-use replayed by the same model (minus the end value). */
    fitted_cost?: number | null;
    baseline_cost?: number | null;
    /** baseline_cost - fitted_cost: what AUTO gains over Normal work all day. */
    vs_baseline_pln?: number | null;
    soc_end?: number | null;
    /** Start and end of the periodic full charge's hold in this plan (D-168). */
    full_window?: [string, string] | null;
    hours: PlannedHour[];
}

/** Planned hour as recorded in the plan history (D-092). */
export interface HistoryPlanned {
    action: PlanAction;
    level: number;
    soc_start: number;
    soc_end: number;
    grid_import: number;
    grid_export: number;
    buy: number;
    sell: number | null;
    pv: number;
    load: number;
    reason: string;
    /** Import - export (kWh). */
    net_kwh: number;
    cost: number | null;
}

export interface HistoryActual {
    imp: number;
    exp: number;
    pv: number | null;
    load: number | null;
    chg: number | null;
    dis: number | null;
    net_kwh: number;
    cost: number | null;
}

export interface HistoryHour {
    start: string;
    planned: HistoryPlanned | null;
    actual: HistoryActual | null;
    /** SOC read when the hour's plan was recorded (close to its start). */
    soc_actual: number | null;
}

/** Result of `voltems/auto/history` (D-092). */
export interface AutoHistory {
    date: string;
    prev: string | null;
    next: string | null;
    hours: HistoryHour[];
    totals: { planned_pln: number; actual_pln: number; difference_pln: number; hours: number };
}

/** Result of `voltems/auto/get`. */
export interface AutoResponse {
    mode: "manual" | "auto";
    settings: AutoSettings;
    error: string | null;
    checked_at: string | null;
    revision: number;
    plan: AutoPlan | null;
    schedule: ScheduleView | null;
    /** The tariff has cheap days (several zones), so the reserve setting applies. */
    reserve_available: boolean;
    /** The storm entity is on now (D-146). */
    storm_active: boolean;
    /** Periodic full charge (D-168); null until its history is read. */
    full_charge?: FullChargeStatus | null;
}

export interface NotifySettings {
    target: string | null;
    persistent: boolean;
    events: Record<string, boolean>;
    summary_hour: number;
}

export interface NotifyView {
    settings: NotifySettings;
    targets: string[];
    categories: string[];
}

export interface BackupSummary {
    id: string;
    created: string;
    reason: string;
    changes: Record<string, "added" | "removed" | "changed">;
}

export interface AuditList {
    events: AuditEventPayload[];
}

/** Battery section (`entry.options.battery`). */
export interface BatteryForm {
    capacity_kwh: number;
    reserve_soc: number;
    wear_cost_pln_kwh: number | null;
    price_pln: number | null;
    cycles: number;
    /** Least profit per kWh sold from the battery (D-130). */
    sell_margin_pln_kwh: number;
    /** Deposit value by season (D-131), else `deposit_value`. */
    deposit_auto: boolean;
    deposit_value: number;
}

export interface SellForm {
    multiplier: number;
    negative_as_zero: boolean;
}

export interface DynamicForm {
    entity_id: string | null;
    role: string;
}

/** `voltems/settings/get` (D-080); the Solcast key is never included. */
/** Electric heating and the outdoor temperature sources (D-133). */
/** Day rhythm (D-134): who is at home when. */
export type RhythmKind = "morning" | "evening";

export interface DayRhythm {
    source: "manual" | "recognized";
    rhythm: RhythmKind;
    /** Weight of the morning rhythm, 0..1. */
    morning: number;
}

export interface RhythmView {
    enabled: boolean;
    /** Enough days of both rhythms in the last 28 days. */
    ready: boolean;
    morning_days: number;
    evening_days: number;
    /** Days of each rhythm needed. */
    needed: number;
    today: DayRhythm | null;
    today_date: string;
    /** Monday of the previous week to Sunday of the next one. */
    days: { day: string; rhythm: RhythmKind | null }[];
}

export interface HeatingForm {
    electric: boolean;
    measure: string | null;
    forecast: string | null;
}

export interface TemperatureCandidate {
    entity_id: string;
    name: string;
    value: number | null;
}

export interface TemperatureCandidates {
    measure: TemperatureCandidate[];
    forecast: TemperatureCandidate[];
    suggested: { measure: string | null; forecast: string | null };
}

export interface SettingsView {
    ready: { inverter: boolean; battery: boolean; tariff: boolean; installation: boolean };
    installation: { normal_variant: string | null; slot_power_w: number | null } | null;
    inverter: { preset: string; fields: number; soc_min: number } | null;
    battery: BatteryForm | null;
    tariff: {
        osd: string;
        product: string;
        meter_clock: string;
        tariff: string;
        osd_name: string | null;
        seller_name: string | null;
        product_name: string | null;
    } | null;
    sell: SellForm;
    heating: HeatingForm;
    dynamic: DynamicForm | null;
    solcast: { configured: boolean; sites: string[]; daily_budget: number | null };
    osds: { id: string; name: string }[];
    meter_clocks: string[];
    roles: string[];
    max_daily_budget: number;
}

export interface ProductOption {
    value: string;
    seller: string;
    tariff: string;
    product: string;
    verified: boolean;
}

export interface DynamicCandidate {
    entity_id: string;
    name: string;
}

/** Result of a settings save: field (or "base") -> i18n error key. */
export interface SaveResult {
    saved: boolean;
    errors: Record<string, string>;
}

/** One day of `voltems/auto/review` (D-102). */
export interface ReviewDay {
    date: string;
    plans: Record<string, number>;
    plan_changes: number;
    failures: number;
    duration_ms: { avg: number | null; max: number | null };
    planned: {
        hours: number;
        cost_pln: number;
        sell_kwh: number;
        sell_pln: number;
        grid_charge_kwh: number;
        hold_hours: number;
    };
    forecast: {
        hours: number;
        pv_planned_kwh: number;
        pv_actual_kwh: number;
        pv_accuracy: number | null;
        load_planned_kwh: number;
        load_actual_kwh: number;
        load_accuracy: number | null;
    };
}

/** Result of `voltems/auto/review`: last 7 days, newest first, and their totals. */
export interface AutoReview {
    days: ReviewDay[];
    totals: {
        plan_changes: number;
        failures: number;
        planned_hours: number;
        sell_kwh: number;
        sell_pln: number;
        grid_charge_kwh: number;
        pv_accuracy: number | null;
        load_accuracy: number | null;
    };
}
