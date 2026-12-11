// @vitest-environment happy-dom
import { afterEach, describe, expect, it } from "vitest";
import type { InverterStatePayload } from "../types/payload";
import "./voltems-energy-flow";
import type { VoltemsEnergyFlow } from "./voltems-energy-flow";

const STATE = {
    read_at: "2026-11-09T10:00:00+00:00",
    heartbeat_at: "2026-11-09T10:00:00+00:00",
    battery_soc: 64,
    battery_power_w: -2100,
    pv_power_w: 7820,
    grid_power_w: -4980,
    load_power_w: 740,
    battery_temperature_c: null,
    battery_voltage_v: null,
    inverter_temperature_dc_c: null,
    inverter_temperature_ac_c: null,
    pv_strings_w: [],
    grid_phases_w: [],
    load_phases_w: [],
} as unknown as InverterStatePayload;

async function mount(state: InverterStatePayload | null): Promise<VoltemsEnergyFlow> {
    const el = document.createElement("voltems-energy-flow") as VoltemsEnergyFlow;
    el.state = state;
    document.body.appendChild(el);
    await el.updateComplete;
    return el;
}

describe("energy flow hub", () => {
    afterEach(() => {
        document.body.innerHTML = "";
    });

    it("shows the VoltEMS mark in the hub disc, active while energy flows (D-090)", async () => {
        const el = await mount(STATE);
        const hub = el.shadowRoot?.querySelector(".hub");
        expect(hub?.classList.contains("active")).toBe(true);
        expect(hub?.querySelector(".hub-core")).not.toBeNull();
        expect(hub?.querySelector(".mark .mark-v")).not.toBeNull();
        expect(hub?.querySelector(".mark .mark-bolt")).not.toBeNull();
    });

    it("keeps the mark muted without data", async () => {
        const el = await mount(null);
        const hub = el.shadowRoot?.querySelector(".hub");
        expect(hub?.classList.contains("active")).toBe(false);
        expect(hub?.querySelector(".mark")).not.toBeNull();
    });
});
