// @vitest-environment happy-dom
import { describe, expect, it } from "vitest";
import type { AutoResponse, PlannedHour } from "../types/admin";
import "./schedule-auto";
import { fittedOff, type VoltemsScheduleAuto } from "./schedule-auto";

async function render(controlOn: boolean, hours: Partial<PlannedHour>[] = []): Promise<string> {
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
        hours,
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

describe("SOC of the fitted programs (D-152)", () => {
    const hour = {
        start: "2026-12-12T05:00:00Z",
        action: "hold",
        level: 1,
        soc_start: 72.5,
        soc_end: 72.5,
        buy: 0.59,
        sell: 0.9,
        sell_estimated: false,
        pv: 0,
        load: 0.5,
        grid_import: 0.5,
        grid_export: 0,
        cost: 0.3,
        reason: "reserve_hold",
        reason_params: { soc: 50 },
    } as PlannedHour;

    it("flags an hour the inverter leaves more than 5 pp from the plan", () => {
        expect(fittedOff({ ...hour, fitted_soc_end: 29.3 })).toBe(true);
        expect(fittedOff({ ...hour, fitted_soc_end: 70 })).toBe(false);
        expect(fittedOff(hour)).toBe(false); // plans adopted before D-152
    });

    it("shows the inverter's SOC next to the plan's", async () => {
        const text = await render(true, [
            { ...hour, fitted_soc_start: 29.3, fitted_soc_end: 29.3 },
        ]);
        expect(text).toContain("73→73%");
        expect(text).toContain("fal. 29 %");
    });
});
