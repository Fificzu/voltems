// @vitest-environment happy-dom
import { describe, expect, it } from "vitest";
import type { ConfiguredPayload, ExecutionView } from "../types/payload";
import "./status-now";
import type { VoltemsNowCard } from "./status-now";

const EXEC: ExecutionView = {
    state: "active",
    held: [],
    tou: "in_sync",
    work_mode: "selling_first",
    read_at: "2026-12-20T12:01:00Z",
    applied_source: "auto",
    applied_at: "2026-12-20T11:00:00Z",
    last_send_ok: true,
    last_send_at: "2026-12-20T11:00:00Z",
    auto_pending: false,
    auto_decision: null,
};

function payload(
    execution: Partial<ExecutionView>,
    auto: Partial<NonNullable<ConfiguredPayload["auto"]>> = {},
) {
    return {
        v: 1,
        configured: true,
        version: null,
        status: "ok",
        issues: [],
        features: { read: true, tou: true, control: true },
        mode: "auto",
        control_enabled: true,
        execution: { ...EXEC, ...execution },
        battery: { capacity_kwh: 30, reserve_soc: 20, soc_min: 10 },
        state: null,
        today: null,
        auto: { mode: "auto", revision: 1, error: null, ...auto },
    } as unknown as ConfiguredPayload;
}

async function text(p: ConfiguredPayload): Promise<string> {
    const el = document.createElement("voltems-now-card") as VoltemsNowCard;
    el.payload = p;
    el.locale = "pl";
    document.body.appendChild(el);
    await el.updateComplete;
    const card = el.shadowRoot?.querySelector("voltems-card") as HTMLElement & {
        updateComplete: Promise<void>;
    };
    await card?.updateComplete;
    const out = (el.shadowRoot?.textContent ?? "").replace(/\s+/g, " ").trim();
    el.remove();
    return out;
}

describe("the Now card says what the inverter runs (docs/12 pt 1)", () => {
    it("shows the confirmed work mode and the program sync", async () => {
        const out = await text(payload({}));
        expect(out).toContain("Falownik Selling First program zgodny · odczyt");
    });

    it("never reads as control before the first send or while held", async () => {
        expect(await text(payload({ state: "not_armed" }))).toContain("czeka na pierwszą wysyłkę");
        const held = await text(payload({ state: "held", held: ["data_not_ok", "something_new"] }));
        expect(held).toContain("wstrzymane nieaktualne dane z falownika, inna przyczyna · odczyt");
    });

    it("says why AUTO's newer plan waits", async () => {
        const out = await text(payload({ auto_pending: true, auto_decision: "too_soon" }));
        expect(out).toContain(
            "AUTO ma nowszy plan: czeka na odstęp 30 min od poprzedniej wysyłki.",
        );
    });

    it("shows AUTO's gain over plain self-use when it is known", async () => {
        const out = await text(
            payload({}, { vs_baseline_pln: 8.16, horizon_end: "2026-12-21T23:00:00Z" }),
        );
        expect(out).toContain("AUTO vs bez sterowania");
        expect(out).toContain("+8,16 zł plan do");
        expect(await text(payload({}, { vs_baseline_pln: null }))).not.toContain(
            "AUTO vs bez sterowania",
        );
    });

    it("lays out each row on its own, the details under the value (mobile 20.12)", async () => {
        const el = document.createElement("voltems-now-card") as VoltemsNowCard;
        el.payload = payload({}, { vs_baseline_pln: 7.4, horizon_end: "2026-12-21T23:00:00Z" });
        el.locale = "pl";
        document.body.appendChild(el);
        await el.updateComplete;
        const rows = [...(el.shadowRoot?.querySelectorAll(".rows > .row") ?? [])];
        expect(rows).toHaveLength(4);
        const inverter = rows[2];
        expect(inverter?.querySelector(".val")?.textContent?.trim()).toBe("Selling First");
        expect(inverter?.querySelector(".detail")?.textContent).toContain("program zgodny");
        expect(rows[3]?.querySelector(".val")?.textContent?.trim()).toBe("+7,40 zł");
        el.remove();
    });
});
