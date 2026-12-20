/**
 * Preview-only stand-in for the schedule backend (websocket_schedule.py). Groups hours into
 * ranges like the compiler does (slot key = SOC + charge, cyclic over midnight) so editing and
 * the X/6 counter behave realistically. Not a second compiler: the real one lives in Python.
 */
import type { AutoHistory, AutoResponse, AutoReview, PlannedHour } from "../src/types/admin";
import type {
    ChecklistItem,
    ControlChecklist,
    ControlPreview,
    ControlSendResult,
    HourSetting,
    Instruction,
    InverterSnapshot,
    ProbeCall,
    ProbeField,
    ProbePlan,
    ProbePreview,
    ProbeResult,
    Profiles,
    RangeInfo,
    ScheduleView,
    Slot,
    TouResponse,
} from "../src/types/schedule";

const NORMAL: HourSetting = {
    mode: "normal",
    tou_soc: 20,
    charge_current_a: 180,
    discharge_current_a: 180,
    export_limit_w: 7500,
    min_sell_price: 0.2,
    pv_export: "by_price",
    grid_charge: false,
    grid_charge_current_a: 100,
    sell_stop_soc: null,
};
const PROFILES: Profiles = {
    normal: NORMAL,
    charge: { ...NORMAL, mode: "charge", tou_soc: 100, grid_charge: true },
    sell: { ...NORMAL, mode: "sell", min_sell_price: 1.1, sell_stop_soc: 50 },
};
const SELL_PRICES = [
    1.126, 1.074, 0.986, 0.977, 0.997, 1.138, 1.685, 1.829, 1.595, 1.062, 0.698, 0.568, 0.577,
    0.813, 1.392, 2.105, 2.07, 1.959, 1.889, 1.956, 1.87, 1.602, 1.365, 1.1,
];
const PHYSICAL: Slot[] = [
    { start: "0:00", soc: 100, power_w: 8000, charge: "grid" },
    { start: "6:00", soc: 20, power_w: 8000, charge: "none" },
    { start: "9:00", soc: 20, power_w: 8000, charge: "none" },
    { start: "13:00", soc: 20, power_w: 8000, charge: "none" },
    { start: "17:00", soc: 20, power_w: 8000, charge: "none" },
    { start: "21:00", soc: 100, power_w: 8000, charge: "grid" },
];

function key(h: HourSetting): string {
    return `${h.tou_soc}|${h.mode === "charge" && h.grid_charge ? "grid" : "none"}`;
}

function ranges(draft: HourSetting[]): RangeInfo[] {
    const result: RangeInfo[] = [];
    draft.forEach((h, hour) => {
        const last = result.at(-1);
        if (last && key(draft[hour - 1] as HourSetting) === key(h)) last.end_hour = hour + 1;
        else
            result.push({
                start_hour: hour,
                end_hour: hour + 1,
                soc: h.tou_soc,
                charge: h.mode === "charge" && h.grid_charge ? "grid" : "none",
            });
    });
    const first = result[0];
    const last = result.at(-1);
    if (
        result.length > 1 &&
        first &&
        last &&
        key(draft[0] as HourSetting) === key(draft[23] as HourSetting)
    ) {
        last.end_hour = first.end_hour + 24;
        result.shift();
    }
    return result;
}

function instruction(draft: HourSetting[], rs: RangeInfo[]): Instruction {
    // Split like the compiler: existing inverter boundaries first, then halves (D-064).
    const physicalStarts = PHYSICAL.map((p) => Number(p.start.split(":")[0]));
    const parts = rs.map((r) => ({ ...r }));
    while (parts.length < 6) {
        const order = [...parts.keys()].sort(
            (a, b) =>
                (parts[b] as RangeInfo).end_hour -
                (parts[b] as RangeInfo).start_hour -
                ((parts[a] as RangeInfo).end_hour - (parts[a] as RangeInfo).start_hour),
        );
        let done = false;
        for (const i of order) {
            const r = parts[i] as RangeInfo;
            const cut = physicalStarts
                .flatMap((h) => [h, h + 24])
                .find((h) => h > r.start_hour && h < r.end_hour);
            if (cut !== undefined) {
                parts.splice(i, 1, { ...r, end_hour: cut }, { ...r, start_hour: cut });
                done = true;
                break;
            }
        }
        if (!done) {
            const r = parts[order[0] as number] as RangeInfo;
            const mid = r.start_hour + Math.floor((r.end_hour - r.start_hour) / 2);
            parts.splice(order[0] as number, 1, { ...r, end_hour: mid }, { ...r, start_hour: mid });
        }
    }
    const slots: Slot[] = parts
        .sort((a, b) => (a.start_hour % 24) - (b.start_hour % 24))
        .map((r) => ({
            start: `${r.start_hour % 24}:00`,
            soc: r.soc,
            power_w: 8000,
            charge: r.charge,
        }));
    const sell = draft.flatMap((h, hour) => (h.mode === "sell" ? [hour] : []));
    const changes = sell.flatMap((hour) =>
        (SELL_PRICES[hour] ?? 0) >= 1.1
            ? [
                  { hour, set: { work_mode: "selling_first", solar_export: true } },
                  { hour: hour + 1, set: { work_mode: "zero_export_load" } },
              ]
            : [],
    );
    return {
        slots: slots.map((s, i) => ({
            ...s,
            changed: {
                time: s.start !== PHYSICAL[i]?.start,
                soc: s.soc !== PHYSICAL[i]?.soc,
                power: false,
                charge: s.charge !== PHYSICAL[i]?.charge,
            },
        })),
        tou_writes: slots.filter(
            (s, i) => s.start !== PHYSICAL[i]?.start || s.soc !== PHYSICAL[i]?.soc,
        ).length,
        runtime: {
            constant: {
                export_limit_power: 7500,
                battery_max_charge_current: 180,
                battery_max_discharge_current: 180,
                grid_charge_enabled: true,
                grid_charge_battery_current: 100,
                ...(changes.length ? {} : { work_mode: "zero_export_load" }),
            },
            initial: changes.length ? { work_mode: "zero_export_load", solar_export: true } : {},
            changes,
            price_based_hours: draft.map((_, h) => h),
            sell_stops: sell.map((hour) => ({ hour, soc: draft[hour]?.sell_stop_soc ?? 50 })),
        },
        control_differences: { solar_export: { expected: true, actual: false } },
        hours: draft.map((h, hour) => {
            const price = SELL_PRICES[hour] ?? null;
            const blocked = h.mode === "sell" && (price ?? 0) < (h.min_sell_price ?? 0);
            return {
                sell_price: price,
                solar_export: !blocked,
                sell_blocked: blocked,
                price_unknown: false,
            };
        }),
    };
}

const CATEGORIES = [
    "errors",
    "plan_change",
    "control_change",
    "stale_data",
    "write_limit",
    "daily_summary",
];

function plannedHours(): PlannedHour[] {
    const start = new Date();
    start.setMinutes(0, 0, 0);
    let soc = 46;
    return Array.from({ length: 27 }, (_, i) => {
        const t = new Date(start.getTime() + i * 3_600_000);
        const h = t.getHours();
        const action: PlannedHour["action"] =
            h >= 22 || h < 5
                ? "grid_charge"
                : h === 18 || h === 19
                  ? "battery_sell"
                  : h === 17 || h === 21
                    ? "hold"
                    : "self_use";
        const before = soc;
        const delta = { grid_charge: 11, battery_sell: -12, hold: 0, self_use: -3 }[action];
        soc = Math.max(20, Math.min(100, soc + delta));
        const buy = h >= 6 && h < 21 ? 1.1937 : 0.5858;
        const sell = SELL_PRICES[h] ?? 1;
        return {
            start: t.toISOString(),
            action,
            level: 1,
            soc_start: before,
            soc_end: soc,
            buy,
            sell,
            sell_estimated: i > 20,
            pv: h >= 9 && h < 15 ? 0.4 : 0,
            load: 1,
            grid_import: action === "grid_charge" ? 4.3 : 0.2,
            grid_export: action === "battery_sell" ? 3.6 : 0,
            cost: action === "battery_sell" ? -6.9 : 0.6,
            reason: action === "hold" ? (h === 17 ? "hold_for_sale" : "hold_wear") : action,
            reason_params: {
                buy,
                later: 1.1937,
                sell: h === 17 ? (SELL_PRICES[18] ?? 1) : sell,
                min: 1.1,
                wear: 0.1,
                at: new Date(t.getTime() + 3_600_000).toISOString(),
            },
        };
    });
}

export class ScheduleMock {
    mode: "manual" | "auto" = "manual";
    onMode: ((mode: "manual" | "auto") => void) | undefined;

    /** Plan vs reality of today (D-092): the plan's past hours with a little drift. */
    history(): AutoHistory {
        const plan = this.autoView().plan;
        const now = Date.now();
        const hours = (plan?.hours ?? []).slice(0, 24).map((h, i) => {
            const net = h.grid_import - h.grid_export;
            const price = net >= 0 ? h.buy : (h.sell ?? 0);
            const past = new Date(h.start).getTime() < now;
            const drift = i % 3 === 0 ? 0.6 : i % 3 === 1 ? 1 : 1.15;
            const actualNet = Number((net * drift).toFixed(2));
            return {
                start: h.start,
                planned: { ...h, net_kwh: net, cost: Number((net * price).toFixed(2)) },
                actual: past
                    ? {
                          imp: Math.max(0, actualNet),
                          exp: Math.max(0, -actualNet),
                          pv: h.pv,
                          load: h.load,
                          chg: null,
                          dis: null,
                          net_kwh: actualNet,
                          cost: Number((actualNet * price).toFixed(2)),
                      }
                    : null,
                soc_actual: h.soc_start + (i % 2 ? 2 : -1),
            };
        });
        const both = hours.filter((h) => h.actual && h.planned.cost !== null);
        const planned = both.reduce((sum, h) => sum + (h.planned.cost ?? 0), 0);
        const actual = both.reduce((sum, h) => sum + (h.actual?.cost ?? 0), 0);
        return {
            date: new Date().toISOString().slice(0, 10),
            prev: null,
            next: null,
            hours,
            totals: {
                planned_pln: Number(planned.toFixed(2)),
                actual_pln: Number(actual.toFixed(2)),
                difference_pln: Number((actual - planned).toFixed(2)),
                hours: both.length,
            },
        };
    }

    /** Week review (D-102): three days of records, the rest empty (history starts on deploy). */
    review(): AutoReview {
        const days = Array.from({ length: 7 }, (_, back) => {
            const d = new Date(Date.now() - back * 86_400_000).toISOString().slice(0, 10);
            const has = back < 3;
            return {
                date: d,
                plans: has ? { first: back === 2 ? 1 : 0, better: 2 + back, soc_drift: 1 } : {},
                plan_changes: has ? 3 + back : 0,
                failures: back === 1 ? 1 : 0,
                duration_ms: has ? { avg: 900 + back * 300, max: 3600 } : { avg: null, max: null },
                planned: {
                    hours: has ? 24 : 0,
                    cost_pln: has ? -12.4 : 0,
                    sell_kwh: has ? 6.4 : 0,
                    sell_pln: has ? 21.3 : 0,
                    grid_charge_kwh: has ? 9.8 : 0,
                    hold_hours: has ? 6 : 0,
                },
                forecast: {
                    hours: has ? 20 : 0,
                    pv_planned_kwh: has ? 12.9 : 0,
                    pv_actual_kwh: has ? 11.2 : 0,
                    pv_accuracy: has ? 0.85 : null,
                    load_planned_kwh: has ? 21.0 : 0,
                    load_actual_kwh: has ? 23.4 : 0,
                    load_accuracy: has ? 0.9 : null,
                },
            };
        });
        return {
            days,
            totals: {
                plan_changes: 12,
                failures: 1,
                planned_hours: 72,
                sell_kwh: 19.2,
                sell_pln: 63.9,
                grid_charge_kwh: 29.4,
                pv_accuracy: 0.85,
                load_accuracy: 0.9,
            },
        };
    }

    /** AUTO preview in Manual (D-125): the draft with a longer evening sale and a hold. */
    autoPreview(): unknown {
        const schedule = this.draft.map((h, hour) =>
            hour >= 16 && hour < 19
                ? { ...h, mode: "sell", tou_soc: hour === 18 ? 25 : 40 }
                : hour >= 10 && hour < 16
                  ? { ...h, mode: "normal", tou_soc: 80 }
                  : h,
        );
        return {
            status: "ok",
            computed_at: new Date().toISOString(),
            strategy: "max_profit",
            schedule,
            merges: 0,
            range_count: 5,
            estimate: {
                ...(this.view() as { estimate: object }).estimate,
                gain: 34.1,
                hours: Array.from({ length: 24 }, (_, k) => {
                    const start = new Date();
                    start.setMinutes(0, 0, 0);
                    start.setHours(start.getHours() + k);
                    const soc = 40 + ((k * 7) % 55);
                    return {
                        start: start.toISOString(),
                        mode: "normal",
                        soc_start: soc,
                        soc_end: soc + 3,
                        selling: false,
                    };
                }),
            },
        };
    }

    autoView(): AutoResponse {
        return {
            mode: this.mode,
            settings: {
                strategy: "max_profit",
                arbitrage: "off",
                hysteresis_pln: 0.2,
                reserve_enabled: false,
                reserve_soc: 50,
                reserve_ready_hour: 0,
                storm_entity: this.stormEntity,
                storm_reserve_soc: 50,
            },
            reserve_available: true,
            storm_active: false,
            error: null,
            checked_at: new Date().toISOString(),
            revision: 1,
            plan: {
                created: new Date().toISOString(),
                strategy: "max_profit",
                arbitrage: "off",
                cost: 18.42,
                terminal_value: 12.1,
                notes: ["sell_estimated"],
                merges: 1,
                loss_pln: 0.12,
                reason: "better",
                gain_pln: 0.64,
                hours: plannedHours(),
            },
            schedule: this.view(),
        };
    }

    private draft: HourSetting[] = Array.from({ length: 24 }, (_, h) =>
        h < 6 || h >= 21 ? { ...PROFILES.charge } : { ...NORMAL },
    );
    private profiles = PROFILES;
    private applied: ScheduleView["applied"] = null;

    view(): ScheduleView {
        const rs = ranges(this.draft);
        const ok = rs.length <= 6;
        return {
            draft: this.draft,
            applied: this.applied
                ? {
                      ...this.applied,
                      matches_draft: JSON.stringify(this.draft) === this.appliedDraft,
                  }
                : null,
            profiles: this.profiles,
            profiles_saved: false,
            installation: {
                normal_variant: "zero_export_load",
                slot_power_w: null,
                slot_power_effective_w: 8000,
            },
            limits: {
                soc_min: 15,
                soc_max: 100,
                charge_current_max_a: 240,
                discharge_current_max_a: 240,
                grid_charge_current_max_a: 185,
                export_limit_max_w: 12000,
            },
            reserve_soc: 20,
            capacity_kwh: 30,
            validation: {
                ok,
                range_count: rs.length,
                max_slots: 6,
                ranges: rs,
                issues: ok
                    ? []
                    : [
                          {
                              code: "too_many_ranges",
                              hours: rs.map((r) => r.start_hour),
                              params: { count: rs.length, max: 6 },
                          },
                      ],
            },
            prices: Array.from({ length: 24 }, (_, h) => ({
                buy: h >= 6 && h < 21 ? 1.1937 : 0.5858,
                sell: SELL_PRICES[h] ?? null,
                tomorrow: h < new Date().getHours(),
            })),
            estimate: {
                cost: -8.16,
                purchase: 29.84,
                revenue: 38.0,
                baseline_cost: 18.62,
                end_value: 5.74,
                baseline_end_value: 3.7,
                gain: 28.82,
                imported: 31.2,
                exported: 15.4,
                sold_from_battery: 14.8,
                soc_end: 46,
                estimated_prices: false,
                hours: [],
            },
            physical: PHYSICAL,
            instruction: ok ? instruction(this.draft, rs) : null,
            sync_status: this.applied ? "out_of_sync" : "no_expected",
            tou_revision: 1,
        };
    }

    private appliedDraft = "";

    handle(msg: { type: string; [key: string]: unknown }): unknown {
        switch (msg.type) {
            case "voltems/schedule/save":
                this.draft = msg.hours as HourSetting[];
                break;
            case "voltems/schedule/reset":
                this.draft = Array.from({ length: 24 }, (_, h) =>
                    h < 6 || h >= 21 ? { ...PROFILES.charge } : { ...NORMAL },
                );
                break;
            case "voltems/schedule/mark_applied":
                this.appliedDraft = JSON.stringify(this.draft);
                this.applied = {
                    at: new Date().toISOString(),
                    matches_draft: true,
                    program: (this.view().instruction?.slots ?? []).map(
                        ({ changed: _c, ...s }) => s,
                    ),
                };
                break;
            case "voltems/schedule/settings":
                if (msg.profiles) this.profiles = msg.profiles as Profiles;
                break;
            case "voltems/tou/get":
                return this.tou();
            case "voltems/tou/snapshot":
                this.snapshots = [this.snapshot(String(msg.label ?? "")), ...this.snapshots];
                return { snapshots: this.snapshots };
            case "voltems/tou/snapshots":
                return { snapshots: this.snapshots };
            case "voltems/control/preview":
                return this.controlPreview(msg.kind === "safe" ? "safe" : "send");
            case "voltems/control/send":
                return this.controlEnabled
                    ? this.sendResult()
                    : { ok: false, status: "blocked", blocked: this.lockBlockers() };
            case "voltems/control/enable": {
                const blocked = this.checklist().blocked;
                if (blocked.length === 0) this.controlEnabled = true;
                return { enabled: this.controlEnabled, blocked };
            }
            case "voltems/control/disable": {
                // The safe profile is a send; switching off itself always succeeds.
                const safe = msg.safe_profile !== false && this.controlEnabled;
                this.controlEnabled = false;
                return { enabled: false, result: safe ? this.sendResult() : null };
            }
            case "voltems/control/probe_preview":
                return this.probePreview(msg.field as string | undefined, msg.value, msg.hold_min);
            case "voltems/control/probe":
                return this.probe(msg.field as string | undefined, msg.value, msg.hold_min);
            case "voltems/control/probe_release": {
                const held = this.held;
                this.held = null;
                return { result: held ? { status: "restored", ...held } : null };
            }
            case "voltems/control/checklist":
                return this.checklist();
            case "voltems/control/confirm":
                if (msg.confirmed) this.confirmed.add(String(msg.item));
                else this.confirmed.delete(String(msg.item));
                return { item: msg.item, confirmed: msg.confirmed };
            case "voltems/auto/mode":
                this.mode = msg.mode as "manual" | "auto";
                this.onMode?.(this.mode);
                return this.autoView();
            case "voltems/auto/get":
                return this.autoView();
            case "voltems/auto/settings":
                if ("storm_entity" in msg) this.stormEntity = (msg.storm_entity as string) || null;
                return this.autoView();
            case "voltems/auto/storm_candidates":
                return {
                    candidates: [
                        {
                            entity_id: "binary_sensor.imgw_burze",
                            name: "IMGW: burze",
                            suggested: true,
                        },
                        {
                            // Long names are common (weather integrations): the select must not
                            // grow wider than the card.
                            entity_id:
                                "binary_sensor.ostrzezenie_meteorologiczne_burze_z_gradem_powiat",
                            name: "Ostrzeżenie meteorologiczne: burze z gradem (powiat poznański)",
                            suggested: true,
                        },
                        // A real home has a hundred or more on/off entities: the search shows.
                        ...[
                            "Czujnik ruchu: korytarz",
                            "Drzwi wejściowe",
                            "Okno: salon",
                            "Pralka: pracuje",
                            "Rezerwa na blackout",
                            "Router: połączenie",
                            "Tryb gości",
                            "Wilgoć: łazienka",
                            "Zmywarka: problem",
                            "Łączność falownika",
                        ].map((name, i) => ({
                            entity_id: `binary_sensor.preview_${i}`,
                            name,
                            suggested: false,
                        })),
                    ],
                };
            case "voltems/auto/preview":
                return this.mode === "auto" ? { status: "auto" } : this.autoPreview();
            case "voltems/auto/history":
                return this.history();
            case "voltems/auto/review":
                return this.review();
            case "voltems/audit/list":
                return { events: this.tou().episodes };
            case "voltems/notify/summary":
                return { sent: true };
            case "voltems/notify/get":
            case "voltems/notify/set":
                return {
                    settings: {
                        target: "mobile_app_pixel_9_pro",
                        persistent: false,
                        events: Object.fromEntries(CATEGORIES.map((c) => [c, true])),
                        summary_hour: 8,
                    },
                    targets: [
                        "mobile_app_pixel_9_pro",
                        "mobile_app_redmi_note_9_pro",
                        "lg_webos_tv",
                    ],
                    categories: CATEGORIES,
                };
            case "voltems/backup/list":
                return {
                    backups: [
                        {
                            id: "a1",
                            created: new Date().toISOString(),
                            reason: "schedule_settings",
                            changes: { profiles: "removed" },
                        },
                        {
                            id: "a2",
                            created: new Date(Date.now() - 86_400_000).toISOString(),
                            reason: "options_flow",
                            changes: { battery: "changed" },
                        },
                    ],
                };
        }
        if (/^voltems\/(notify|backup|config)\//.test(msg.type)) {
            return { sent: true, applied: false, changes: { battery: "changed" } };
        }
        return this.view();
    }

    snapshots: InverterSnapshot[] = [];
    confirmed = new Set<string>();
    /** Quiet period still running in the preview (minutes; 0 = quiet). */
    quietLeft = 6;
    stormEntity: string | null = null;
    unlocked = false;
    /**
     * Control taken over. The UI preview stays before that (off, refused); the voltems.pl
     * simulator starts with it on, so sends and test writes can be tried (they reach no inverter).
     */
    controlEnabled = false;
    /** A test write holding its value (until released). */
    held: ProbePlan | null = null;

    /** The voltems.pl simulator: control on, checklist met, a fresh copy of the settings. */
    startControlled(): void {
        this.unlocked = true;
        this.quietLeft = 0;
        this.confirmed = new Set(["proxmox_snapshot", "present"]);
        if (!this.snapshots.some((s) => s.complete)) this.snapshots = [this.snapshot("")];
        this.controlEnabled = true;
    }

    /** Why a send is refused with control off: the write lock first, when locked. */
    lockBlockers(): string[] {
        if (this.controlEnabled) return [];
        return this.unlocked ? ["control_off"] : ["writes_locked", "control_off"];
    }

    /** A send with control on: every previewed write done and read back. */
    sendResult(): ControlSendResult {
        const preview = this.controlPreview("send");
        const status = (n: number) => (n > 0 ? "committed" : "nothing_to_do");
        return {
            ok: true,
            status: "committed",
            blocked: [],
            tou: status(preview.tou.calls.length),
            tou_written: preview.tou.calls.length,
            tou_reason: null,
            runtime: status(preview.runtime.calls.length),
            runtime_written: preview.runtime.calls.length,
            runtime_reason: null,
        };
    }

    /** A test write with control on: done and restored, or held for the chosen minutes. */
    probe(field: string | undefined, value: unknown, hold: unknown): ProbeResult {
        if (!this.controlEnabled) return { status: "blocked", blocked: this.lockBlockers() };
        const preview = this.probePreview(field, value, hold);
        if (preview.error || !preview.plan) {
            return { status: "rejected", reason: preview.error ?? "invalid" };
        }
        const holdMin = Number(hold ?? 0);
        if (holdMin > 0) {
            this.held = preview.plan;
            const until = new Date(Date.now() + holdMin * 60_000).toISOString();
            return { status: "holding", ...preview.plan, restore_at: until };
        }
        return { status: "restored", ...preview.plan };
    }

    /** Test write (D-106) as the backend would answer with control off: preview only, blocked. */
    probePreview(field: string | undefined, value: unknown, hold: unknown): ProbePreview {
        const fields: ProbeField[] = [
            {
                field: "prog1_capacity",
                entity_id: "number.deye_prog1_capacity",
                domain: "number",
                state: "20",
                min: 15,
                max: 100,
                step: 1,
                unit: "%",
            },
            {
                field: "prog1_power",
                entity_id: "number.deye_prog1_power",
                domain: "number",
                state: "7500",
                min: 0,
                max: 12000,
                step: 100,
                unit: "W",
            },
            {
                field: "prog1_charge",
                entity_id: "select.deye_prog1_charge",
                domain: "select",
                state: "No Grid or Gen",
                options: ["No Grid or Gen", "Allow Grid", "Allow Gen", "Allow Grid & Gen"],
            },
            {
                field: "prog2_time",
                entity_id: "select.deye_prog2_time",
                domain: "select",
                state: "6:00",
                options: ["5:00", "5:15", "5:30", "5:45", "6:00", "6:15"],
            },
            {
                field: "work_mode",
                entity_id: "select.deye_work_mode",
                domain: "select",
                state: "Zero Export To Load",
                options: ["Selling First", "Zero Export To Load", "Zero Export To CT"],
            },
            {
                field: "solar_export",
                entity_id: "switch.deye_solar_export",
                domain: "switch",
                state: "on",
            },
            {
                field: "export_limit_power",
                entity_id: "number.deye_export_limit_power",
                domain: "number",
                state: "12000",
                min: 0,
                max: 12000,
                step: 100,
                unit: "W",
            },
        ];
        const result: ProbePreview = {
            fields,
            holds: [0, 5, 15, 30],
            blocked: this.lockBlockers(),
            holding: null,
            plan: null,
            calls: [],
            error: null,
        };
        const f = fields.find((x) => x.field === field);
        if (!f) return result;
        const before: number | string | boolean =
            f.domain === "number"
                ? Number(f.state)
                : f.domain === "switch"
                  ? f.state === "on"
                  : (f.state ?? "");
        if (value === before) return { ...result, error: "same_value" };
        const holdMin = Number(hold ?? 0);
        if (holdMin > 0 && f.field.endsWith("_capacity") && Number(value) < 20) {
            return { ...result, error: "below_reserve" };
        }
        const call = (order: number, role: "write" | "restore", v: unknown): ProbeCall => {
            const text = typeof v === "boolean" ? (v ? "on" : "off") : String(v);
            const service =
                f.domain === "number"
                    ? "number.set_value"
                    : f.domain === "select"
                      ? "select.select_option"
                      : `switch.turn_${v ? "on" : "off"}`;
            const data: Record<string, unknown> =
                f.domain === "number"
                    ? { entity_id: f.entity_id, value: Number(v) }
                    : f.domain === "select"
                      ? { entity_id: f.entity_id, option: v }
                      : { entity_id: f.entity_id };
            return {
                order,
                role,
                field: f.field,
                entity_id: f.entity_id,
                value: text,
                service,
                data,
            };
        };
        return {
            ...result,
            plan: {
                field: f.field,
                entity_id: f.entity_id,
                before,
                after: value as number | string | boolean,
                hold_min: holdMin,
            },
            calls: [call(1, "write", value), call(2, "restore", before)],
        };
    }

    /** Like the backend before control is taken over: locked, a few minutes of quiet left. */
    checklist(): ControlChecklist {
        const item = (
            key: string,
            ok: boolean,
            blocker: string,
            params: Record<string, unknown> = {},
        ): ChecklistItem => ({
            key,
            ok,
            manual: false,
            info: false,
            blocker: ok ? null : blocker,
            params,
        });
        const snapshot = this.snapshots.find((s) => s.complete);
        const manual = (key: string, blocker: string): ChecklistItem => ({
            key,
            ok: this.confirmed.has(key),
            manual: true,
            info: false,
            blocker: this.confirmed.has(key) ? null : blocker,
            params: {},
        });
        const preview = this.controlPreview("send");
        const items = [
            item("writes_unlocked", this.unlocked, "writes_locked"),
            item("data_ok", true, "data_not_ok"),
            item("tou_readable", true, "readback_incomplete"),
            item("quiet", this.quietLeft === 0, "external_changes", {
                remaining_min: this.quietLeft,
                in_progress: false,
                quiet_min: 15,
            }),
            item("recent_snapshot", Boolean(snapshot), "no_recent_snapshot", {
                created: snapshot?.created ?? null,
                max_age_h: 24,
            }),
            {
                key: "preview",
                ok: true,
                manual: false,
                info: true,
                blocker: null,
                params: { writes: preview.tou.calls.length + preview.runtime.calls.length },
            },
            manual("proxmox_snapshot", "proxmox_not_confirmed"),
            manual("present", "presence_not_confirmed"),
        ];
        return {
            items,
            blocked: items.flatMap((i) => (i.blocker ? [i.blocker] : [])),
            unlocked: this.unlocked,
            enabled: this.controlEnabled,
        };
    }

    /** Write preview (D-098): what a send would call, with control off. */
    controlPreview(kind: "send" | "safe"): ControlPreview {
        const call = (
            order: number,
            group: "tou" | "runtime",
            field: string,
            entityId: string,
            before: string,
            after: string,
            service: string,
            data: Record<string, unknown>,
        ) => ({ order, group, field, entity_id: entityId, before, after, service, data });
        return {
            kind,
            source: kind === "safe" ? "safe" : this.mode === "auto" ? "auto" : "manual",
            unlocked: this.unlocked,
            enabled: this.controlEnabled,
            armed: this.controlEnabled,
            blocked: this.lockBlockers(),
            tou: {
                error: null,
                calls: [
                    call(
                        1,
                        "tou",
                        "prog2_time",
                        "select.deye_prog2_time",
                        "6:00",
                        "5:00",
                        "select.select_option",
                        { entity_id: "select.deye_prog2_time", option: "5:00" },
                    ),
                    call(
                        2,
                        "tou",
                        "prog1_capacity",
                        "number.deye_prog1_capacity",
                        "100",
                        "90",
                        "number.set_value",
                        { entity_id: "number.deye_prog1_capacity", value: 90 },
                    ),
                ],
            },
            runtime: {
                hour: new Date().getHours(),
                error: null,
                calls: [
                    call(
                        3,
                        "runtime",
                        "work_mode",
                        "select.deye_load_limit",
                        "Essentials",
                        "Allow Export",
                        "select.select_option",
                        { entity_id: "select.deye_load_limit", option: "Allow Export" },
                    ),
                ],
            },
        };
    }

    /** Copy of the mock inverter as `voltems/tou/snapshot` would take it (D-094). */
    snapshot(label: string): InverterSnapshot {
        const tou = this.tou();
        const values: InverterSnapshot["values"] = { ...tou.controls };
        tou.actual?.forEach((slot, i) => {
            values[`prog${i + 1}_time`] = slot.start;
            values[`prog${i + 1}_capacity`] = slot.soc;
            values[`prog${i + 1}_power`] = slot.power_w;
            values[`prog${i + 1}_charge`] = slot.charge;
        });
        return { created: new Date().toISOString(), label, values, complete: true };
    }

    tou(): TouResponse {
        const now = Date.now();
        return {
            revision: 1,
            status: this.applied ? "out_of_sync" : "no_expected",
            differences: this.applied ? [[3, "time"]] : [],
            actual: PHYSICAL,
            unreadable_fields: [],
            controls: {
                use_timer: true,
                work_mode: "zero_export_load",
                solar_export: false,
                export_limit_power: 7500,
                grid_charge_enabled: true,
                grid_charge_battery_current: 100,
                battery_max_charge_current: 180,
                battery_max_discharge_current: 180,
                priority_load: false,
            },
            open_episode: null,
            episodes: [
                {
                    ts: new Date(now - 3_600_000).toISOString(),
                    type: "tou_change",
                    severity: "info",
                    key: "tou_change_external",
                    params: { fields: 0, transitions: 2 },
                    details: {
                        start: new Date(now - 3_620_000).toISOString(),
                        end: new Date(now - 3_606_000).toISOString(),
                        transitions: 2,
                        changes: { solar_export: { before: false, after: false, transitions: 2 } },
                    },
                },
                {
                    ts: new Date(now - 86_400_000).toISOString(),
                    type: "tou_change",
                    severity: "info",
                    key: "tou_change_external",
                    params: { fields: 3, transitions: 4 },
                    details: {
                        start: new Date(now - 86_460_000).toISOString(),
                        end: new Date(now - 86_400_000).toISOString(),
                        transitions: 4,
                        changes: {
                            prog2_time: { before: "1:00", after: "6:00", transitions: 1 },
                            prog3_time: { before: "6:00", after: "9:00", transitions: 1 },
                            prog2_capacity: { before: 85, after: 20, transitions: 1 },
                            work_mode: {
                                before: "zero_export_load",
                                after: "selling_first",
                                transitions: 1,
                            },
                        },
                    },
                },
            ],
        };
    }
}
