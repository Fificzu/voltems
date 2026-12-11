// @vitest-environment happy-dom
import { describe, expect, it } from "vitest";
import type { AutoResponse } from "../types/admin";
import "./schedule-auto";
import type { VoltemsScheduleAuto } from "./schedule-auto";

async function render(controlOn: boolean): Promise<string> {
    const el = document.createElement("voltems-schedule-auto") as VoltemsScheduleAuto;
    const plan = {
        reason: "start",
        gain_pln: null,
        cost: -21.15,
        strategy: "max_profit",
        arbitrage: "single",
        created: "2026-12-02T19:55:48Z",
        merges: 0,
        loss_pln: 0,
        notes: [],
        hours: [],
    };
    el.auto = { mode: "auto", plan, error: null, schedule: null } as unknown as AutoResponse;
    el.controlOn = controlOn;
    document.body.append(el);
    await el.updateComplete;
    const text = el.shadowRoot?.textContent ?? "";
    el.remove();
    return text;
}

describe("AUTO plan card (D-139)", () => {
    it("says AUTO controls the inverter when control is on", async () => {
        const text = await render(true);
        expect(text).toContain("AUTO steruje falownikiem");
        expect(text).not.toContain("Tryb podglądu");
        expect(text).not.toContain("Instrukcja z planu"); // AUTO sends the plan itself
    });

    it("keeps the shadow-mode note when control is off", async () => {
        const text = await render(false);
        expect(text).toContain("Tryb podglądu");
        expect(text).toContain("Instrukcja z planu");
    });
});
