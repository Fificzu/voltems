/** Pure helpers of the schedule screen (no Lit, testable). */
import type {
    DraftEstimate,
    HourSetting,
    Mode,
    RangeInfo,
    ScheduleView,
    Slot,
} from "../types/schedule";
import { hourOf } from "./prices";

export const MODES: readonly Mode[] = ["normal", "charge", "sell"];
export const HOURS = 24;

/** "06-07" label of an hour row. */
export function hourLabel(hour: number): string {
    const pad = (h: number) => String(h % 24).padStart(2, "0");
    return `${pad(hour)}-${pad(hour + 1)}`;
}

/** "22:00-23:00" heading of one hour. */
export function hourRangeLabel(hour: number): string {
    return `${hour % 24}:00-${(hour + 1) % 24}:00`;
}

/** "21:00-6:00" for a range (end may be > 24). */
export function rangeLabel(range: RangeInfo): string {
    return `${range.start_hour % 24}:00-${range.end_hour % 24}:00`;
}

/** Index of the range (slot group) covering ``hour``, or -1. */
export function rangeOfHour(ranges: readonly RangeInfo[], hour: number): number {
    return ranges.findIndex((r) => {
        const h = hour < r.start_hour ? hour + 24 : hour;
        return h >= r.start_hour && h < r.end_hour;
    });
}

/** Copy of the mode's profile, keeping nothing of the previous hour (D-060). */
export function fromProfile(view: ScheduleView, mode: Mode): HourSetting {
    return { ...view.profiles[mode] };
}

/** Draft with ``hours`` replaced by ``setting``. */
export function applyToHours(
    draft: readonly HourSetting[],
    hours: Iterable<number>,
    setting: HourSetting,
): HourSetting[] {
    const next = [...draft];
    for (const hour of hours) next[hour] = { ...setting };
    return next;
}

export function sameSetting(a: HourSetting, b: HourSetting): boolean {
    return (Object.keys(a) as (keyof HourSetting)[]).every((k) => a[k] === b[k]);
}

/**
 * Grid charging current spread evenly over ``hours`` hours to go from ``fromSoc`` to
 * ``targetSoc`` (D-060 "Rozłóż ładowanie równo"). Rounded up to whole amps, capped at ``maxA``.
 * Returns null when nothing has to be charged or the inputs are unusable.
 */
export function spreadChargeCurrent(opts: {
    capacityKwh: number;
    fromSoc: number;
    targetSoc: number;
    hours: number;
    voltageV: number;
    efficiency?: number;
    maxA?: number | null;
}): number | null {
    const { capacityKwh, fromSoc, targetSoc, hours, voltageV } = opts;
    const efficiency = opts.efficiency ?? 0.95;
    if (hours <= 0 || voltageV <= 0 || capacityKwh <= 0 || targetSoc <= fromSoc) return null;
    const kwh = ((targetSoc - fromSoc) / 100) * capacityKwh;
    const amps = Math.ceil((kwh * 1000) / efficiency / (voltageV * hours));
    return opts.maxA != null ? Math.min(amps, opts.maxA) : amps;
}

/**
 * Default "SOC at the start" of an even grid charge: the battery's SOC now when the selected
 * hours include the current one (charging starts now), else the reserve (a later window: the
 * battery will have discharged by then, so the current SOC would give too little current).
 */
export function spreadStartSoc(opts: {
    hours: readonly number[];
    nowHour: number;
    socNow: number | null | undefined;
    reserveSoc: number;
}): { soc: number; source: "now" | "reserve" } {
    const { hours, nowHour, socNow, reserveSoc } = opts;
    if (socNow != null && Number.isFinite(socNow) && hours.includes(nowHour)) {
        return { soc: Math.round(socNow), source: "now" };
    }
    return { soc: reserveSoc, source: "reserve" };
}

/**
 * Toggle one hour, or with Shift a whole run like in a spreadsheet: every hour from ``anchor``
 * (the last clicked one) to ``hour``, inclusive, takes the state the clicked hour gets. No wrap
 * past midnight (the list runs 0-23).
 */
export function toggleHours(
    selection: ReadonlySet<number>,
    hour: number,
    anchor: number | undefined,
    shift: boolean,
): Set<number> {
    const next = new Set(selection);
    const select = !selection.has(hour);
    const [from, to] =
        shift && anchor !== undefined
            ? [Math.min(anchor, hour), Math.max(anchor, hour)]
            : [hour, hour];
    for (let h = from; h <= to; h++) {
        if (select) next.add(h);
        else next.delete(h);
    }
    return next;
}

/** Hours left for charging over ``hours``: the current one counts only what is left of it. */
export function spreadHours(hours: readonly number[], now: Date, timeZone?: string): number {
    const parts = new Intl.DateTimeFormat("en-GB", {
        hour: "2-digit",
        minute: "2-digit",
        hourCycle: "h23",
        timeZone,
    }).formatToParts(now);
    const hour = Number(parts.find((p) => p.type === "hour")?.value);
    const minute = Number(parts.find((p) => p.type === "minute")?.value);
    if (!hours.includes(hour)) return hours.length;
    return hours.length - minute / 60;
}

/** "8,1" for 8.13 h, "9" for whole hours. */
export function formatHours(hours: number, locale?: string): string {
    return new Intl.NumberFormat(locale, { maximumFractionDigits: 1 }).format(hours);
}

/** Hours (sorted) of a selection set. */
export function sortedHours(selection: ReadonlySet<number>): number[] {
    return [...selection].sort((a, b) => a - b);
}

/** "0:00" -> "00:00" (as the inverter shows it). */
export function padTime(value: string): string {
    const [h, m] = value.split(":");
    return `${(h ?? "0").padStart(2, "0")}:${m ?? "00"}`;
}

export interface TouCell<T> {
    value: T;
    /** The value in the compared program when it differs, else undefined. */
    other?: T | undefined;
}

export interface TouRow {
    program: number;
    grid: TouCell<boolean>;
    from: TouCell<string>;
    /** End = next program's start; the last one closes the day to program 1. */
    to: TouCell<string>;
    power: TouCell<number>;
    soc: TouCell<number>;
}

function cell<T>(value: T, other: T | undefined): TouCell<T> {
    return other === undefined || other === value ? { value } : { value, other };
}

/**
 * Rows like the inverter's Time Of Use screen: every program as a range "from - to", the end
 * being the next start (the last one wraps to program 1). ``other`` marks differing cells.
 */
export function touRows(slots: readonly Slot[], other?: readonly Slot[] | null): TouRow[] {
    const isGrid = (s: Slot | undefined) =>
        s === undefined ? undefined : s.charge === "grid" || s.charge === "grid_gen";
    const end = (list: readonly Slot[] | null | undefined, i: number) =>
        list?.length ? padTime((list[(i + 1) % list.length] as Slot).start) : undefined;
    return slots.map((slot, i) => {
        const o = other?.[i];
        return {
            program: i + 1,
            grid: cell(isGrid(slot) as boolean, isGrid(o)),
            from: cell(padTime(slot.start), o ? padTime(o.start) : undefined),
            to: cell(end(slots, i) as string, end(other, i)),
            power: cell(slot.power_w, o?.power_w),
            soc: cell(slot.soc, o?.soc),
        };
    });
}

/**
 * A grid charge whose target is at most the reserve (e.g. a 13-15 "Allow Grid" at 20 %):
 * the inverter only tops the battery up to the reserve, usually nothing happens.
 */
export function isReserveTopUp(hour: HourSetting, reserveSoc: number, socMin: number): boolean {
    return (
        hour.mode === "charge" && hour.grid_charge && hour.tou_soc <= Math.max(reserveSoc, socMin)
    );
}

export interface HourSoc {
    start: number;
    end: number;
}

/** Expected SOC per local hour from an estimate (its next 24 h). */
export function socByHour(
    estimate: DraftEstimate | null | undefined,
    timeZone?: string,
): Map<number, HourSoc> {
    const out = new Map<number, HourSoc>();
    for (const h of estimate?.hours ?? []) {
        const hour = hourOf(h.start, timeZone);
        if (!out.has(hour)) out.set(hour, { start: h.soc_start, end: h.soc_end });
    }
    return out;
}

/** SOC this close to the slot SOC counts as at it (estimate rounding). */
const AT_FLOOR_PP = 0.5;

/**
 * Short-label key of an hour: a Sell hour starting with the battery at its slot SOC sells nothing
 * from the battery, it only sends the PV surplus to the grid ("pv_export", D-136).
 */
export function modeKey(hour: HourSetting, socStart: number | undefined): Mode | "pv_export" {
    if (hour.mode === "sell" && socStart !== undefined && socStart <= hour.tou_soc + AT_FLOOR_PP)
        return "pv_export";
    return hour.mode;
}

/** Label key of a planned hour: a sale that only exports PV has its own (D-136). */
export function planActionKey(hour: { action: string; reason?: string | null }): string {
    return hour.reason === "pv_export" ? "pv_export" : hour.action;
}
