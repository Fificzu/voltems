// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from "vitest";
import { ScheduleMock } from "../../preview/schedule-mock";
import { reasonText, sendOutcome } from "../lib/control-text";
import type { HomeAssistant } from "../types/hass";
import "./control-card";
import "./control-send";
import type { VoltemsControlCard } from "./control-card";
import type { VoltemsControlSend } from "./control-send";

type Msg = { type: string; [k: string]: unknown };
/** Answers a message, or throws (a websocket error) for the types in `failing`. */
function hassWith(mock: ScheduleMock, failing: Set<string>, calls: Msg[] = []): HomeAssistant {
    return {
        connection: {
            sendMessagePromise: vi.fn(async (msg: Msg) => {
                calls.push(msg);
                if (failing.has(msg.type)) throw { code: "unknown_error", message: "boom" };
                return mock.handle(msg);
            }),
        },
        config: { time_zone: "Europe/Warsaw" },
    } as unknown as HomeAssistant;
}

const shadow = (el: Element) => el.shadowRoot as ShadowRoot;

afterEach(() => {
    document.body.innerHTML = "";
});

async function mountCard(mock: ScheduleMock, failing: Set<string>, calls: Msg[] = []) {
    const el = document.createElement("voltems-control-card") as VoltemsControlCard;
    el.hass = hassWith(mock, failing, calls);
    el.enabled = mock.controlEnabled;
    document.body.appendChild(el);
    await el.updateComplete;
    return el;
}

async function openDisable(el: VoltemsControlCard) {
    shadow(el).querySelector<HTMLButtonElement>(".actions .btn")?.click();
    await vi.waitFor(() => expect(el.disableOpen).toBe(true));
    await el.updateComplete;
    return shadow(el).querySelector("voltems-overlay") as HTMLElement;
}

const confirmButton = (dialog: HTMLElement) =>
    dialog.querySelector<HTMLButtonElement>(".actions .btn.primary");

describe("control card errors (review 20.12, 1.8)", () => {
    it("disable: no answer keeps the dialog with the error and a retry", async () => {
        const mock = new ScheduleMock();
        mock.controlEnabled = true;
        const failing = new Set(["voltems/control/disable"]);
        const calls: Msg[] = [];
        const el = await mountCard(mock, failing, calls);
        const dialog = await openDisable(el);
        confirmButton(dialog)?.click();
        await vi.waitFor(() => expect(el.disableError).toBe(true));
        await el.updateComplete;
        expect(el.disableOpen).toBe(true);
        expect(dialog.textContent).toContain("Nie udało się wyłączyć sterowania");
        expect(confirmButton(dialog)?.textContent?.trim()).toBe("Spróbuj ponownie");
        failing.clear();
        confirmButton(dialog)?.click();
        await vi.waitFor(() => expect(el.disableOpen).toBe(false));
        expect(calls.filter((c) => c.type === "voltems/control/disable")).toHaveLength(2);
    });

    it("disable: a safe profile that was not loaded is said, control is off", async () => {
        const mock = new ScheduleMock();
        mock.controlEnabled = true;
        const el = await mountCard(mock, new Set());
        const handle = mock.handle.bind(mock);
        mock.handle = (msg: Msg) =>
            msg.type === "voltems/control/disable"
                ? {
                      enabled: false,
                      result: {
                          ok: false,
                          status: "rolled_back",
                          tou: "rolled_back",
                          tou_written: 1,
                          tou_reason: "readback_timeout",
                      },
                  }
                : handle(msg);
        const dialog = await openDisable(el);
        confirmButton(dialog)?.click();
        await vi.waitFor(() => expect(el.safeFailed).toBeDefined());
        await el.updateComplete;
        const text = dialog.textContent ?? "";
        expect(el.disableOpen).toBe(true);
        expect(text).toContain(
            "Sterowanie jest wyłączone, ale profil bezpieczny nie został wgrany",
        );
        expect(text).toContain("falownik nie potwierdził zapisu w czasie");
        expect(text).not.toContain("readback_timeout");
        confirmButton(dialog)?.click();
        await el.updateComplete;
        expect(el.disableOpen).toBe(false);
    });

    it("disable: a blocked safe profile lists the blockers as words", async () => {
        const mock = new ScheduleMock();
        mock.controlEnabled = true;
        const el = await mountCard(mock, new Set());
        const handle = mock.handle.bind(mock);
        mock.handle = (msg: Msg) =>
            msg.type === "voltems/control/disable"
                ? {
                      enabled: false,
                      result: { ok: false, status: "blocked", blocked: ["off_grid", "new_code"] },
                  }
                : handle(msg);
        const dialog = await openDisable(el);
        confirmButton(dialog)?.click();
        await vi.waitFor(() => expect(el.safeFailed).toBeDefined());
        await el.updateComplete;
        const text = dialog.textContent ?? "";
        expect(text).toContain("Falownik pracuje bez sieci");
        expect(text).toContain("Nieznana przeszkoda");
        expect(text).not.toContain("new_code");
    });

    it("disable: a loaded safe profile closes the dialog", async () => {
        const mock = new ScheduleMock();
        mock.controlEnabled = true;
        const el = await mountCard(mock, new Set());
        const dialog = await openDisable(el);
        confirmButton(dialog)?.click();
        await vi.waitFor(() => expect(el.disableOpen).toBe(false));
        expect(el.safeFailed).toBeUndefined();
    });

    it("enable: no answer is an error, not an empty list of blockers", async () => {
        const mock = new ScheduleMock();
        mock.unlocked = true;
        mock.quietLeft = 0;
        mock.snapshots = [mock.snapshot("kopia")];
        const el = await mountCard(mock, new Set(["voltems/control/enable"]));
        await (el as unknown as { enable: () => Promise<void> }).enable();
        await el.updateComplete;
        expect(el.enableError).toBe(true);
        expect(el.blocked).toBeUndefined();
        expect(shadow(el).querySelector(".note.error")?.textContent).toContain(
            "Nie udało się włączyć sterowania",
        );
    });
});

describe("send outcome words", () => {
    it("translates reasons and never shows an unknown code", () => {
        expect(reasonText("busy")).toBe("trwa inny zapis");
        expect(reasonText("something_new")).toBe("nieznana przyczyna, szczegóły w dzienniku");
        const o = sendOutcome({ status: "weird", tou: "weird_status", tou_reason: "x_y" });
        expect(o.tou).toBe("Program ToU: nieznany wynik");
        expect(o.bad).toBe(true);
    });
});

describe("control send errors (review 20.12, 1.8)", () => {
    it("a failed preview stops asking and offers a retry", async () => {
        const mock = new ScheduleMock();
        const failing = new Set(["voltems/control/preview"]);
        const calls: Msg[] = [];
        const el = document.createElement("voltems-control-send") as VoltemsControlSend;
        el.hass = hassWith(mock, failing, calls);
        document.body.appendChild(el);
        await vi.waitFor(() => expect(el.loadError).toBe(true));
        for (let i = 0; i < 5; i++) await el.updateComplete;
        expect(calls.filter((c) => c.type === "voltems/control/preview")).toHaveLength(1);
        const retry = shadow(el).querySelector<HTMLButtonElement>(".retry");
        expect(retry?.textContent?.trim()).toBe("Spróbuj ponownie");
        failing.clear();
        retry?.click();
        await vi.waitFor(() => expect(el.preview).toBeDefined());
        expect(el.loadError).toBe(false);
    });

    it("a failed send stays visible after the preview reloads", async () => {
        const mock = new ScheduleMock();
        mock.controlEnabled = true;
        const failing = new Set(["voltems/control/send"]);
        const el = document.createElement("voltems-control-send") as VoltemsControlSend;
        el.hass = hassWith(mock, failing);
        document.body.appendChild(el);
        await vi.waitFor(() => expect(el.preview).toBeDefined());
        await (el as unknown as { send: () => Promise<void> }).send();
        await el.updateComplete;
        expect(el.sendError).toBe(true);
        expect(shadow(el).querySelector(".note.error")?.textContent).toContain(
            "Nie udało się wysłać",
        );
    });
});
