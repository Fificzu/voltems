/** Manual schedule payloads (custom_components/voltems/websocket_schedule.py, D-067). */

export type Mode = "normal" | "charge" | "sell";
export type PvExport = "by_price" | "always" | "never";
export type SlotChargeValue = "none" | "grid" | "gen" | "grid_gen";
export type NormalVariant = "zero_export_load" | "zero_export_ct";
export type ControlValue = string | number | boolean;

/** Copy of the inverter settings (D-094); `complete` = every field was readable. */
export interface InverterSnapshot {
    created: string;
    label: string;
    values: Record<string, ControlValue | null>;
    complete: boolean;
}

/** Result of `voltems/tou/snapshots` and `voltems/tou/snapshot`. */
export interface SnapshotList {
    snapshots: InverterSnapshot[];
}

/** One hour of the draft (`hour_to_dict`). */
export interface HourSetting {
    mode: Mode;
    tou_soc: number;
    charge_current_a: number;
    discharge_current_a: number;
    export_limit_w: number;
    min_sell_price: number | null;
    pv_export: PvExport;
    grid_charge: boolean;
    grid_charge_current_a: number | null;
    sell_stop_soc: number | null;
}

export type Profiles = Record<Mode, HourSetting>;

export interface Slot {
    start: string;
    soc: number;
    power_w: number;
    charge: SlotChargeValue;
}

export interface InstructionSlot extends Slot {
    changed: { time: boolean; soc: boolean; power: boolean; charge: boolean };
}

export interface ScheduleIssue {
    code: string;
    hours: number[];
    params: Record<string, number | string | null>;
}

export interface RangeInfo {
    start_hour: number;
    /** May exceed 24 for a range over midnight (21 -> 30 = 21:00-6:00). */
    end_hour: number;
    soc: number;
    charge: SlotChargeValue;
}

export interface Instruction {
    slots: InstructionSlot[];
    /** Field writes needed on the inverter (null = cannot tell). */
    tou_writes: number | null;
    runtime: {
        constant: Record<string, ControlValue>;
        initial: Record<string, ControlValue>;
        changes: { hour: number; set: Record<string, ControlValue> }[];
        price_based_hours: number[];
        sell_stops: { hour: number; soc: number }[];
    };
    control_differences: Record<string, { expected: ControlValue; actual: ControlValue | null }>;
    hours: {
        sell_price: number | null;
        solar_export: boolean;
        sell_blocked: boolean;
        price_unknown: boolean;
    }[];
}

export type SyncStatus = "in_sync" | "out_of_sync" | "no_expected" | "unreadable";

/** `estimate` of the schedule view (D-117): the draft over the next 24 h against Normal. */
export interface DraftEstimate {
    cost: number;
    purchase: number;
    revenue: number;
    baseline_cost: number;
    end_value: number;
    baseline_end_value: number;
    gain: number;
    imported: number;
    exported: number;
    sold_from_battery: number;
    soc_end: number | null;
    estimated_prices: boolean;
    /** Sales and the energy part of purchases count at this value of the deposit (D-131). */
    deposit_value?: number;
    hours: { start: string; mode: string; soc_start: number; soc_end: number; selling: boolean }[];
}

export interface ScheduleView {
    draft: HourSetting[];
    /** null: not enough data to estimate; absent: older backend. */
    estimate?: DraftEstimate | null;
    /** Market prices of each hour's next occurrence (D-111, D-114); null = unknown. */
    prices?: { buy: number | null; sell: number | null; tomorrow?: boolean }[];
    applied: { at: string; matches_draft: boolean; program: Slot[] } | null;
    profiles: Profiles;
    profiles_saved: boolean;
    installation: {
        normal_variant: NormalVariant | null;
        slot_power_w: number | null;
        slot_power_effective_w: number | null;
    };
    limits: {
        soc_min: number;
        soc_max: number;
        charge_current_max_a: number | null;
        discharge_current_max_a: number | null;
        grid_charge_current_max_a: number | null;
        export_limit_max_w: number | null;
    };
    reserve_soc: number;
    capacity_kwh: number;
    validation: {
        ok: boolean;
        range_count: number;
        max_slots: number;
        ranges: RangeInfo[];
        issues: ScheduleIssue[];
    };
    physical: Slot[] | null;
    instruction: Instruction | null;
    sync_status: SyncStatus;
    tou_revision: number;
}

export interface EpisodeChange {
    before: ControlValue;
    after: ControlValue;
    transitions: number;
}

export interface AuditEventPayload {
    ts: string;
    type: string;
    severity: "info" | "warning" | "error";
    key: string;
    params: Record<string, number | string>;
    details: {
        start?: string;
        end?: string;
        transitions?: number;
        changes?: Record<string, EpisodeChange>;
    };
}

/** Result of `voltems/tou/get`. */
export interface TouResponse {
    revision: number;
    status: SyncStatus;
    differences: [number, string][];
    actual: Slot[] | null;
    unreadable_fields: string[];
    controls: Record<string, ControlValue | null>;
    open_episode: AuditEventPayload["details"] | null;
    episodes: AuditEventPayload[];
}

/** One service call of a write preview (D-098), in execution order. */
export interface PlannedCall {
    order: number;
    group: "tou" | "runtime";
    field: string;
    entity_id: string;
    before: string;
    after: string;
    service: string;
    data: Record<string, unknown>;
}

/** Result of `voltems/control/preview`. */
export interface ControlPreview {
    kind: "send" | "safe";
    source: "auto" | "manual" | "safe";
    unlocked: boolean;
    enabled: boolean;
    /** Automatic writes run (after the first send since switching on, D-108). */
    armed: boolean;
    /** Why sending is not possible now (empty = it is). */
    blocked: string[];
    tou: { error: string | null; calls: PlannedCall[] };
    runtime: { hour: number; error: string | null; calls: PlannedCall[] };
}

/** One line of `voltems/control/checklist` (D-105). */
export interface ChecklistItem {
    key: string;
    ok: boolean;
    manual: boolean;
    info: boolean;
    blocker: string | null;
    params: Record<string, unknown>;
}

/** `voltems/control/checklist`: the conditions for switching control on. */
export interface ControlChecklist {
    items: ChecklistItem[];
    /** Unmet items as blocking reasons (empty = control may start). */
    blocked: string[];
    unlocked: boolean;
    enabled: boolean;
}

/** A field that may be test-written (D-106), as read now; only range attributes. */
export interface ProbeField {
    field: string;
    entity_id: string;
    domain: "number" | "select" | "switch" | "time";
    state: string | null;
    min?: number;
    max?: number;
    step?: number;
    options?: string[];
    unit?: string;
}

export interface ProbePlan {
    field: string;
    entity_id: string;
    before: number | string | boolean;
    after: number | string | boolean;
    hold_min: number;
}

/** One of the two calls of a test write: the write, then the restore. */
export interface ProbeCall {
    order: number;
    role: "write" | "restore";
    field: string;
    entity_id: string;
    value: string;
    service: string;
    data: Record<string, unknown>;
}

/** `voltems/control/probe_preview`. */
export interface ProbePreview {
    fields: ProbeField[];
    holds: number[];
    blocked: string[];
    holding: ProbePlan | null;
    plan: ProbePlan | null;
    calls: ProbeCall[];
    error: string | null;
    /** Experimental preset (D-158): write domains still waiting for a restored test write. */
    verification?: { experimental: boolean; missing: string[] };
}

/** Result of `voltems/control/probe` (or of a restore). */
export interface ProbeResult extends Partial<ProbePlan> {
    status: "restored" | "holding" | "rejected" | "rolled_back" | "failed" | "blocked" | "error";
    reason?: string | null;
    restore_at?: string | null;
    blocked?: string[];
    error?: string;
}

/** Result of `voltems/control/send`. */
export interface ControlSendResult {
    /** The backend's verdict (also false when blocked); older backends leave it out. */
    ok?: boolean;
    status: string;
    blocked?: string[];
    tou?: string;
    tou_written?: number;
    tou_reason?: string | null;
    runtime?: string;
    runtime_written?: number;
    runtime_reason?: string | null;
}

/** `voltems/control/disable`: control is always off afterwards; `result` of the safe profile. */
export interface ControlDisableResponse {
    enabled: boolean;
    result: ControlSendResult | null;
}

/** `voltems/control/enable`: on, or the blockers that refused it. */
export interface ControlEnableResponse {
    enabled: boolean;
    blocked: string[];
}
