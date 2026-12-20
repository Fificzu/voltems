/** Test write of one field (D-106): names, outcomes and proposed values, without the UI. */
import { has, t } from "../i18n/i18n";
import type { ProbeField, ProbePreview, ProbeResult } from "../types/schedule";
import { blockerText, reasonText } from "./control-text";

/** A value a test write can set. */
export type ProbeValue = number | string | boolean;

const SLOT_FIELD = /^prog(\d)_(time|capacity|power|charge)$/;

/** Readable name of an inverter field ("Program 2: SOC", "Limit eksportu"). */
export function probeFieldLabel(field: string): string {
    const slot = SLOT_FIELD.exec(field);
    if (slot) {
        return t("control.probe.slot_field", {
            n: Number(slot[1]),
            part: t(`control.probe.part.${slot[2]}`),
        });
    }
    const key = `schedule.control.${field}`;
    return has(key) ? t(key) : field;
}

/** Outcome of a test write in words. */
export function probeResultText(r: ProbeResult): string {
    if (r.status === "blocked") {
        return t("control.probe.result.blocked", {
            reasons: (r.blocked ?? []).map(blockerText).join(" "),
        });
    }
    if (r.status === "error") {
        return t("control.probe.result.error", { error: t(`control.probe.error.${r.error}`) });
    }
    return t(`control.probe.result.${r.status}`, {
        field: probeFieldLabel(r.field ?? ""),
        value: String(r.after ?? ""),
        before: String(r.before ?? ""),
        reason: reasonText(r.reason),
    });
}

/** "HH:MM" a quarter of an hour after a time entity's "HH:MM:SS" (never the same value). */
export function nextQuarter(state: string | null): string {
    const [h, m] = (state ?? "00:00").split(":").map(Number);
    const minutes = ((((h || 0) * 60 + (m || 0) + 15) % 1440) + 1440) % 1440;
    const pad = (n: number) => String(n).padStart(2, "0");
    return `${pad(Math.floor(minutes / 60))}:${pad(minutes % 60)}`;
}

/** What an experimental preset still needs before sends (D-158); empty when nothing. */
export function verificationText(v: ProbePreview["verification"]): string {
    if (!v?.experimental) return "";
    if (!v.missing.length) return t("control.probe.verify.done");
    return t("control.probe.verify.missing", {
        domains: v.missing.map((d) => t(`control.probe.verify.domain.${d}`)).join(", "),
    });
}

/** A value next to the current one, never the same (what the form proposes first). */
export function initialValue(f: ProbeField): ProbeValue {
    if (f.domain === "switch") return f.state !== "on";
    if (f.domain === "select") return f.options?.find((o) => o !== f.state) ?? f.state ?? "";
    if (f.domain === "time") return nextQuarter(f.state);
    // A value next to the current one (5 steps up, or down at the top): never the same.
    const now = Number(f.state ?? f.min ?? 0);
    const step = (f.step ?? 1) * 5;
    const up = now + step;
    return f.max === undefined || up <= f.max ? up : Math.max(f.min ?? now - step, now - step);
}
