// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from "vitest";
import { ScheduleMock } from "../../preview/schedule-mock";
import type { AutoHistory } from "../types/admin";
import type { HomeAssistant } from "../types/hass";
import "./schedule-actual";
import "./schedule-auto";
import type { VoltemsScheduleActual } from "./schedule-actual";
import type { VoltemsScheduleAuto } from "./schedule-auto";

type Pending = {
    msg: { type: string; date?: string };
    resolve: (v: unknown) => void;
    reject: (e: unknown) => void;
};

/** Answers only when the test says so, in any order. */
function manualHass(pending: Pending[]): HomeAssistant {
    return {
        connection: {
            sendMessagePromise: (msg: { type: string; date?: string }) =>
                new Promise((resolve, reject) => pending.push({ msg, resolve, reject })),
        },
        config: { time_zone: "Europe/Warsaw" },
    } as unknown as HomeAssistant;
}

const historyOf = (date: string): AutoHistory => ({
    ...new ScheduleMock().history(),
    date,
    prev: "2026-12-17",
    next: "2026-12-19",
});

afterEach(() => {
    document.body.innerHTML = "";
});

describe("plan vs reality: switching days (docs/12, 4.1)", () => {
    it("shows the last day asked for, whatever order the answers come in", async () => {
        const pending: Pending[] = [];
        const el = document.createElement("voltems-schedule-actual") as VoltemsScheduleActual;
        el.hass = manualHass(pending);
        document.body.appendChild(el);
        await vi.waitFor(() => expect(pending).toHaveLength(1)); // today
        pending[0]?.resolve(historyOf("2026-12-20"));
        await vi.waitFor(() => expect(el.history?.date).toBe("2026-12-20"));

        el.day = "2026-12-18";
        await vi.waitFor(() => expect(pending).toHaveLength(2));
        el.day = "2026-12-17";
        await vi.waitFor(() => expect(pending).toHaveLength(3));
        expect(pending.map((p) => p.msg.date)).toEqual([undefined, "2026-12-18", "2026-12-17"]);

        pending[2]?.resolve(historyOf("2026-12-17"));
        await vi.waitFor(() => expect(el.history?.date).toBe("2026-12-17"));
        pending[1]?.resolve(historyOf("2026-12-18")); // late: ignored
        await el.updateComplete;
        await new Promise((r) => setTimeout(r, 0));
        expect(el.history?.date).toBe("2026-12-17");
    });

    it("ignores a late error and retries a failed current day", async () => {
        const pending: Pending[] = [];
        const el = document.createElement("voltems-schedule-actual") as VoltemsScheduleActual;
        el.hass = manualHass(pending);
        document.body.appendChild(el);
        await vi.waitFor(() => expect(pending).toHaveLength(1));
        el.day = "2026-12-18";
        await vi.waitFor(() => expect(pending).toHaveLength(2));
        pending[0]?.reject(new Error("late"));
        await new Promise((r) => setTimeout(r, 0));
        await el.updateComplete;
        expect(el.shadowRoot?.querySelector(".action-error")).toBeNull();

        pending[1]?.reject(new Error("offline"));
        await vi.waitFor(() =>
            expect(el.shadowRoot?.querySelector(".action-error")).not.toBeNull(),
        );
        el.shadowRoot?.querySelector<HTMLButtonElement>(".action-error .btn")?.click();
        await vi.waitFor(() => expect(pending).toHaveLength(3));
        expect(pending[2]?.msg.date).toBe("2026-12-18");
        pending[2]?.resolve(historyOf("2026-12-18"));
        await vi.waitFor(() => expect(el.history?.date).toBe("2026-12-18"));
        await el.updateComplete;
        expect(el.shadowRoot?.querySelector(".action-error")).toBeNull();
    });
});

describe("AUTO hours for a screen reader (docs/12, 4.2)", () => {
    it("are native buttons in list items, each with a full name", async () => {
        const mock = new ScheduleMock();
        mock.mode = "auto";
        const el = document.createElement("voltems-schedule-auto") as VoltemsScheduleAuto;
        el.auto = mock.autoView();
        el.timeZone = "Europe/Warsaw";
        document.body.appendChild(el);
        await el.updateComplete;
        const buttons = [...(el.shadowRoot?.querySelectorAll("button.row") ?? [])];
        expect(buttons.length).toBeGreaterThan(0);
        for (const b of buttons) {
            expect(b.getAttribute("role")).toBeNull();
            expect(b.parentElement?.tagName).toBe("LI");
            expect(b.parentElement?.parentElement?.tagName).toBe("UL");
        }
        const name = buttons[0]?.getAttribute("aria-label") ?? "";
        expect(name).toMatch(
            /^\S.*, \d{2}:\d{2}: .+\. SOC \d+ → \d+ %\. Zakup .+ zł\/kWh, sprzedaż .+\./,
        );
    });
});
