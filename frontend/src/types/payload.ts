/** Snapshot streamed by `voltems/subscribe` (see custom_components/voltems/websocket_api.py). */

export type DataStatus = "ok" | "stale" | "data_unavailable" | "mapping_error";

export interface InverterStatePayload {
    read_at: string;
    heartbeat_at: string;
    battery_soc: number;
    /** > 0 discharge, < 0 charge (D-026). */
    battery_power_w: number;
    pv_power_w: number;
    /** > 0 import, < 0 export (D-026). */
    grid_power_w: number;
    load_power_w: number;
    battery_temperature_c: number | null;
    battery_voltage_v: number | null;
    inverter_temperature_dc_c: number | null;
    inverter_temperature_ac_c: number | null;
    pv_strings_w: (number | null)[];
    grid_phases_w: (number | null)[];
    load_phases_w: (number | null)[];
    fault: string | null;
}

export interface TodayPayload {
    since: string;
    pv_kwh: number | null;
    load_kwh: number | null;
    grid_import_kwh: number | null;
    grid_export_kwh: number | null;
    battery_charge_kwh: number | null;
    battery_discharge_kwh: number | null;
    /** Where the values come from (D-035). */
    source: "inverter" | "statistics" | "mixed" | null;
}

/** One priced hour (custom_components/voltems/data/prices.py, `PriceHour.to_dict`). */
export interface PriceRow {
    /** Hour start, ISO with offset (UTC). */
    start: string;
    zone: string | null;
    buy_source: "catalog" | "dynamic" | null;
    buy_components: { id: string; pln_kwh: number }[];
    buy_net_pln_kwh: number | null;
    buy_final_pln_kwh: number | null;
    sell_source: "rce" | null;
    /** Hourly RCE, net PLN/kWh (mean of 4 quarters). */
    rce_pln_kwh: number | null;
    sell_final_pln_kwh: number | null;
    estimated: boolean;
    complete: boolean;
}

export interface TariffInfo {
    osd: string;
    tariff: string;
    seller: string;
    product: string;
    zones: string[];
    verified: boolean;
    meter_clock: "local" | "winter";
    dynamic_entity: string | null;
    dynamic_role: "all_in" | "energy_only" | null;
}

/** Result of `voltems/prices/get`. */
export interface PricesResponse {
    day: string;
    revision: number;
    rce_complete: boolean;
    vat_rate: number | null;
    tariff: TariffInfo | null;
    sell: { multiplier: number; negative_as_zero: boolean };
    rows: PriceRow[];
}

/** One forecast hour, kWh (custom_components/voltems/data/forecast_service.py). */
export interface ForecastRow {
    start: string;
    pv_p50: number | null;
    pv_p10: number | null;
    pv_p90: number | null;
    pv_actual: number | null;
    load: number | null;
    load_actual: number | null;
}

export interface ForecastSummary {
    pv_p50: number | null;
    pv_p10: number | null;
    pv_p90: number | null;
    pv_complete: boolean;
    load: number | null;
    produced: number | null;
    remaining: number | null;
    /** produced / forecast until now (1 = as forecast); null while that forecast is small. */
    realization: number | null;
    /** Forecast (p50) from midnight until now; today only. */
    expected_so_far?: number | null;
}

export type SolcastStatus = "ok" | "waiting" | "auth_error" | "rate_limited" | "busy" | "error";

/** Result of `voltems/forecast/get`. */
/** How far the consumption forecast has learned (D-133). */
export interface ConsumptionStatus {
    history_days: number;
    learning: boolean;
    full_days?: number;
    /** v3: from the outdoor temperature; v2: history only. */
    model?: "v2" | "v3";
    heating?: boolean;
    temperature_source?: string | null;
    temperature_days?: number;
    temperature_needed?: number;
    open_meteo?: boolean;
    /** 1 - mean day error over the last 7 days, null with too few days. */
    accuracy?: number | null;
}

export interface ForecastResponse {
    day: string;
    revision: number;
    solcast: {
        status: SolcastStatus;
        last_fetch: string | null;
        next_update: string | null;
        used_today: number;
        daily_budget: number;
        sites: string[];
    } | null;
    consumption: ConsumptionStatus;
    /** actual / p50 over the last full days, null without data. */
    accuracy: number | null;
    summary: ForecastSummary;
    rows: ForecastRow[];
}

/** Price part of the subscription snapshot. */
export interface PricesSnapshot {
    revision: number;
    tariff_configured: boolean;
    now: PriceRow | null;
    /** Today's PLN (D-045), approximate; null without statistics. */
    today_money: {
        bought_pln: number;
        sold_pln: number;
        balance_pln: number;
        bought_kwh: number;
        sold_kwh: number;
        complete: boolean;
    } | null;
}

export interface ConfiguredPayload {
    v: number;
    configured: true;
    version: string | null;
    status: DataStatus;
    issues: string[];
    features: { read: boolean; tou: boolean; control: boolean };
    mode: "manual" | "auto";
    control_enabled: boolean;
    /** What VoltEMS can tell about the inverter now (20.12, docs/12 pt 1). */
    execution?: ExecutionView;
    battery: { capacity_kwh: number; reserve_soc: number; soc_min: number };
    state: InverterStatePayload | null;
    today: TodayPayload | null;
    prices?: PricesSnapshot;
    forecast?: { revision: number; configured: boolean };
    /** Physical ToU watch (D-066): revision moves on every real change. */
    tou?: { revision: number; status: "in_sync" | "out_of_sync" | "no_expected" | "unreadable" };
    /** AUTO planner (D-073). */
    auto?: {
        mode: "manual" | "auto";
        revision: number;
        error: string | null;
        /** The adopted plan's gain over plain self-use and the end of its horizon (20.12). */
        vs_baseline_pln?: number | null;
        horizon_end?: string | null;
    };
    stats?: { revision: number };
}

export interface ExecutionView {
    /** off: control off (AUTO only proposes); not_armed: before the first send; held: nothing
     * automatic now (see held); active. */
    state: "off" | "not_armed" | "held" | "active";
    held: string[];
    tou: "in_sync" | "out_of_sync" | "no_expected" | "unreadable";
    /** The work mode read from the inverter (canonical, e.g. selling_first). */
    work_mode: string | null;
    read_at: string | null;
    applied_source: "auto" | "manual" | null;
    applied_at: string | null;
    last_send_ok: boolean | null;
    last_send_at: string | null;
    /** AUTO's adopted schedule differs from the sent one; auto_decision says why it waits. */
    auto_pending: boolean;
    auto_decision: string | null;
}

export interface UnconfiguredPayload {
    v: number;
    configured: false;
    /** Which required sections are set (D-080); null/absent when no entry is loaded. */
    setup?: { inverter: boolean; battery: boolean; tariff: boolean; installation: boolean } | null;
}

export type VoltemsPayload = ConfiguredPayload | UnconfiguredPayload;

/** Statistics period (E7, D-079). */
export type StatsPeriod = "day" | "week" | "month" | "year";

/** Money and energy of a range; hourly netted grid (D-041). */
export interface StatsTotals {
    sold_kwh: number;
    sold_pln: number;
    bought_kwh: number;
    bought_pln: number;
    balance_pln: number;
    pv_kwh: number;
    load_kwh: number;
    export_kwh: number;
    import_kwh: number;
    charge_kwh: number;
    discharge_kwh: number;
    self_consumption: number | null;
    export_exceeds_pv: boolean;
    self_sufficiency: number | null;
    battery_efficiency: number | null;
    hours: number;
    missing: number;
}

/** A bar / list row: hour start (ISO UTC) in the day view, else a local date (YYYY-MM-DD). */
export interface StatsBucket extends StatsTotals {
    start: string;
}

/** `voltems/stats/get`. */
export interface StatsResponse {
    period: StatsPeriod;
    first: string;
    end: string;
    prev: string | null;
    next: string | null;
    revision: number;
    totals: StatsTotals;
    buckets: StatsBucket[];
    backfilled: boolean;
    backfill: { running: boolean; done: number; total: number; first: string | null };
}
