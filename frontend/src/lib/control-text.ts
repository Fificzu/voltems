/** Words for the codes of inverter writes: blockers, outcomes and their reasons. */
import { has, t, tOr } from "../i18n/i18n";
import type { ControlSendResult } from "../types/schedule";

/** Why a write is blocked; an unknown code gets a generic text, never the code. */
export function blockerText(code: string): string {
    return tOr(`control.blocked.${code}`, "control.blocked.unknown");
}

/** Why a write failed (a guard rejection, a readback timeout ...), as words. */
export function reasonText(code: string | null | undefined): string {
    return code ? tOr(`control.reason.${code}`, "control.reason.unknown") : "";
}

/** What to do about a failed send, for the reasons that have advice (D-128). */
export function failureHint(reason: string | null | undefined): string | null {
    const key = `control.send.hint.${reason}`;
    return reason && has(key) ? t(key) : null;
}

/** One part of a send ("zapisano (pól: 3)", "odrzucono (trwa inny zapis)"). */
function partText(
    status: string | undefined,
    written: number | undefined,
    reason: string | null | undefined,
): string | null {
    if (!status) return null;
    return tOr(`control.status.${status}`, "control.status.unknown", {
        written: written ?? 0,
        reason: reasonText(reason),
    });
}

const GOOD = ["committed", "applied", "nothing_to_do"];

/** A send's outcome as lines of text, and whether any part went wrong. */
export interface SendOutcome {
    blocked: string | null;
    tou: string | null;
    hint: string | null;
    runtime: string | null;
    bad: boolean;
}

export function sendOutcome(r: ControlSendResult): SendOutcome {
    if (r.status === "blocked") {
        const reasons = (r.blocked ?? []).map(blockerText).join(" ");
        return {
            blocked: t("control.send.result_blocked", { reasons }),
            tou: null,
            hint: null,
            runtime: null,
            bad: true,
        };
    }
    const tou = partText(r.tou, r.tou_written, r.tou_reason);
    const runtime = partText(r.runtime, r.runtime_written, r.runtime_reason);
    return {
        blocked: null,
        tou: tou ? t("control.send.result_tou", { status: tou }) : null,
        hint: failureHint(r.tou_reason),
        runtime: runtime ? t("control.send.result_runtime", { status: runtime }) : null,
        bad: r.ok === false || [r.tou, r.runtime].some((s) => s !== undefined && !GOOD.includes(s)),
    };
}
