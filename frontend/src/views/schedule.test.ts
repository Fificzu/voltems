// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from "vitest";
import { ScheduleMock } from "../../preview/schedule-mock";
import type { VoltemsSegmented } from "../components/voltems-segmented";
import type { HomeAssistant } from "../types/hass";
import type { ConfiguredPayload } from "../types/payload";
import type { ScheduleView } from "../types/schedule";
import "./view-schedule";
import { previewDiffs, previewSummary } from "../lib/auto-preview";
import type { VoltemsViewSchedule } from "./view-schedule";

const PAYLOAD = {
    v: 1,
    configured: true,
    version: __VOLTEMS_VERSION__,
    status: "ok",
    issues: [],
    features: { read: true, tou: true, control: true },
    mode: "manual",
    control_enabled: false,
    battery: { capacity_kwh: 30, reserve_soc: 20, soc_min: 15 },
    state: null,
    today: null,
    tou: { revision: 1, status: "no_expected" },
} as unknown as ConfiguredPayload;

async function mount(payload: ConfiguredPayload = PAYLOAD) {
    const mock = new ScheduleMock();
    const calls: { type: string; [key: string]: unknown }[] = [];
    const hass = {
        connection: {
            sendMessagePromise: vi.fn(async (msg: { type: string; [key: string]: unknown }) => {
                calls.push(msg);
                return mock.handle(msg);
            }),
        },
        config: { time_zone: "Europe/Warsaw" },
    } as unknown as HomeAssistant;
    const el = document.createElement("voltems-view-schedule") as VoltemsViewSchedule;
    el.hass = hass;
    el.payload = payload;
    document.body.appendChild(el);
    await vi.waitFor(() => expect(el.view).toBeDefined());
    await el.updateComplete;
    return { el, calls, mock };
}

const root = (el: Element) => el.shadowRoot as ShadowRoot;

/** Every element under `node`, nested shadow roots included (the cards are elements). */
function deepAll(node: Element): Element[] {
    const out: Element[] = [];
    const walk = (n: Element | ShadowRoot) => {
        for (const child of n.querySelectorAll("*")) {
            out.push(child);
            if (child.shadowRoot) walk(child.shadowRoot);
        }
    };
    if (node.shadowRoot) walk(node.shadowRoot);
    return out;
}

function deep<T extends Element = HTMLElement>(node: Element, selector: string): T | null {
    return (deepAll(node).find((e) => e.matches(selector)) as T | undefined) ?? null;
}

/** Text of `node`'s shadow tree, nested shadow roots included. */
function deepText(node: Element): string {
    let text = "";
    const walk = (n: Node) => {
        if (n.nodeType === Node.TEXT_NODE) text += n.textContent ?? "";
        if (n instanceof Element && n.shadowRoot) n.shadowRoot.childNodes.forEach(walk);
        n.childNodes.forEach(walk);
    };
    walk(node);
    return text;
}

/** Wait until `el` and every element inside it rendered. */
async function settled(el: Element): Promise<void> {
    for (let i = 0; i < 3; i++) {
        await Promise.all(
            [el, ...deepAll(el)].map(
                (e) => (e as Element & { updateComplete?: Promise<unknown> }).updateComplete,
            ),
        );
    }
}

afterEach(() => {
    document.body.innerHTML = "";
});

describe("schedule view", () => {
    it("loads the draft and the physical program", async () => {
        const { el, calls } = await mount();
        expect(calls.map((c) => c.type).sort()).toEqual([
            "voltems/auto/preview", // the AUTO preview card (D-125)
            "voltems/schedule/get",
            "voltems/tou/get",
        ]);
        await settled(el);
        expect(deepText(el)).toContain("2/6 zakresów");
        const list = root(el).querySelector("voltems-schedule-list");
        await (list as unknown as { updateComplete: Promise<void> }).updateComplete;
        expect(list?.shadowRoot?.querySelectorAll(".row")).toHaveLength(24);
    });

    it("edits an hour only in the draft and sends one save", async () => {
        const { el, calls } = await mount();
        const list = root(el).querySelector("voltems-schedule-list") as HTMLElement;
        list.dispatchEvent(
            new CustomEvent("hour-open", { detail: { hour: 17 }, bubbles: true, composed: true }),
        );
        await el.updateComplete;
        expect(el.editing?.hours).toEqual([17]);
        const sell = el.view?.profiles.sell;
        if (!el.editing || !sell) throw new Error("editor not open");
        el.editing = { ...el.editing, value: { ...sell } };
        await (el as unknown as { applyEdit: () => Promise<void> }).applyEdit();
        const saves = calls.filter((c) => c.type === "voltems/schedule/save");
        expect(saves).toHaveLength(1);
        const saved = (saves[0]?.hours ?? []) as { mode: string }[];
        expect(saved[17]?.mode).toBe("sell");
        expect(el.editing).toBeUndefined();
        expect(el.view?.draft[17]?.mode).toBe("sell");
        expect(calls.some((c) => c.type.includes("mark_applied"))).toBe(false);
    });

    it("bulk-edits the selected hours", async () => {
        const { el, calls } = await mount();
        const list = root(el).querySelector("voltems-schedule-list") as HTMLElement;
        for (const hour of [10, 11]) {
            list.dispatchEvent(
                new CustomEvent("hour-toggle", { detail: { hour }, bubbles: true, composed: true }),
            );
        }
        await el.updateComplete;
        expect([...el.selection]).toEqual([10, 11]);
        await settled(el);
        expect(deep(el, ".selbar")?.textContent).toContain("Zaznaczonych: 2");
        deep<HTMLButtonElement>(el, ".selbar .primary")?.click();
        await el.updateComplete;
        expect(el.editing?.hours).toEqual([10, 11]);
        if (!el.editing) throw new Error("editor not open");
        el.editing = { ...el.editing, value: { ...el.editing.value, tou_soc: 60 } };
        await (el as unknown as { applyEdit: () => Promise<void> }).applyEdit();
        const hours = calls.filter((c) => c.type === "voltems/schedule/save").at(-1)?.hours as {
            tou_soc: number;
        }[];
        expect(hours[10]?.tou_soc).toBe(60);
        expect(hours[11]?.tou_soc).toBe(60);
        expect(hours[12]?.tou_soc).toBe(20);
        expect(el.selection.size).toBe(0);
    });

    it("marks the draft as set by hand from the instruction", async () => {
        const { el, calls } = await mount();
        await (el as unknown as { markApplied: () => Promise<void> }).markApplied();
        expect(calls.some((c) => c.type === "voltems/schedule/mark_applied")).toBe(true);
        expect(el.view?.applied?.matches_draft).toBe(true);
    });
});

describe("mode switch (review 20.12, 1.8)", () => {
    const modeSwitch = (el: Element) =>
        root(el).querySelector("voltems-segmented") as VoltemsSegmented;
    const pick = async (el: VoltemsViewSchedule, mode: string) => {
        const radio = [...(modeSwitch(el).shadowRoot?.querySelectorAll("button") ?? [])].find((b) =>
            b.textContent?.includes(mode),
        );
        radio?.click();
        await el.updateComplete;
    };

    it("switches at once while control is off", async () => {
        const { el, calls } = await mount();
        await pick(el, "AUTO");
        await vi.waitFor(() =>
            expect(calls.filter((c) => c.type === "voltems/auto/mode")).toEqual([
                { type: "voltems/auto/mode", mode: "auto" },
            ]),
        );
        expect(root(el).querySelector("voltems-overlay[open]")).toBeNull();
    });

    it("asks first while control is on; cancel keeps the mode", async () => {
        const { el, calls } = await mount({ ...PAYLOAD, control_enabled: true });
        await pick(el, "AUTO");
        const dialog = root(el).querySelector("voltems-overlay[open]");
        expect(dialog?.getAttribute("heading")).toBe("Przełączyć na AUTO?");
        expect(dialog?.textContent).toContain("falownik zacznie wykonywać plan AUTO");
        expect(calls.some((c) => c.type === "voltems/auto/mode")).toBe(false);
        expect(modeSwitch(el).value).toBe("manual");
        dialog?.querySelector<HTMLButtonElement>(".btn:not(.primary)")?.click();
        await el.updateComplete;
        expect(el.modeConfirm).toBeUndefined();
        expect(calls.some((c) => c.type === "voltems/auto/mode")).toBe(false);
        expect(modeSwitch(el).value).toBe("manual");
    });

    it("switches after the confirmation and locks the switch meanwhile", async () => {
        const { el, calls } = await mount({ ...PAYLOAD, control_enabled: true });
        await pick(el, "AUTO");
        const dialog = root(el).querySelector("voltems-overlay[open]");
        dialog?.querySelector<HTMLButtonElement>(".btn.primary")?.click();
        await el.updateComplete;
        expect(modeSwitch(el).disabled).toBe(true);
        expect(modeSwitch(el).value).toBe("auto");
        await vi.waitFor(() => expect(el.busy).toBe(false));
        expect(calls.filter((c) => c.type === "voltems/auto/mode")).toHaveLength(1);
        el.payload = {
            ...PAYLOAD,
            control_enabled: true,
            auto: { mode: "auto", revision: 2 },
        } as unknown as ConfiguredPayload;
        await el.updateComplete;
        expect(el.pendingMode).toBeUndefined();
        expect(modeSwitch(el).disabled).toBe(false);
    });
});

describe("action errors (review 20.12, 5.7)", () => {
    it("a failed save stays next to the editor's button, with a retry", async () => {
        const { el, calls, mock } = await mount();
        const handle = mock.handle.bind(mock);
        let fail = true;
        mock.handle = (msg: { type: string; [key: string]: unknown }) => {
            if (msg.type === "voltems/schedule/save" && fail) throw new Error("offline");
            return handle(msg);
        };
        const list = root(el).querySelector("voltems-schedule-list") as HTMLElement;
        list.dispatchEvent(
            new CustomEvent("hour-open", { detail: { hour: 5 }, bubbles: true, composed: true }),
        );
        await el.updateComplete;
        await (el as unknown as { applyEdit: () => Promise<boolean> }).applyEdit();
        await el.updateComplete;
        await settled(el);
        const sheet = () => deep(el, "voltems-overlay[open]");
        expect(el.editing).toBeDefined();
        const error = sheet()?.querySelector(".action-error");
        expect(error?.textContent).toContain("Nie udało się");
        // Another action succeeding does not hide it (the old shared flag did).
        (el as unknown as { previews: { refresh: (force: boolean) => void } }).previews.refresh(
            true,
        );
        await vi.waitFor(() =>
            expect(calls.filter((c) => c.type === "voltems/auto/preview")).toHaveLength(2),
        );
        await settled(el);
        expect(sheet()?.querySelector(".action-error")).not.toBeNull();
        expect(root(el).querySelector(":scope > .note.error")).toBeNull(); // nothing at the top
        fail = false;
        sheet()?.querySelector<HTMLButtonElement>(".action-error .btn")?.click();
        await vi.waitFor(() => expect(el.editing).toBeUndefined());
        await settled(el);
        expect(deep(el, ".action-error")).toBeNull();
    });
});

describe("draft confirm (17.11)", () => {
    const card = (el: VoltemsViewSchedule) =>
        deep(el, "voltems-schedule-draft-card.draft") as HTMLElement & {
            view: ScheduleView;
            updateComplete: Promise<unknown>;
        };
    const confirm = (el: VoltemsViewSchedule) =>
        card(el).shadowRoot?.querySelector(".confirm") as HTMLButtonElement;

    it("pulses only while the inverter does not run the draft", async () => {
        const { el } = await mount();
        await settled(el);
        const view = el.view;
        const instruction = view?.instruction;
        if (!view || !instruction) throw new Error("no instruction");
        expect(Object.keys(instruction.control_differences).length).toBeGreaterThan(0);
        expect(confirm(el).classList.contains("pulse")).toBe(true);
        card(el).view = {
            ...view,
            instruction: { ...instruction, tou_writes: 0, control_differences: {} },
        };
        await card(el).updateComplete;
        expect(confirm(el).classList.contains("pulse")).toBe(false);
        card(el).view = {
            ...view,
            instruction: { ...instruction, tou_writes: 2, control_differences: {} },
        };
        await card(el).updateComplete;
        expect(confirm(el).classList.contains("pulse")).toBe(true);
    });

    it("shows the draft bar once the draft card is off screen, not with a selection", async () => {
        const { el } = await mount();
        await settled(el);
        expect(deep(el, ".dbar")).toBeNull();
        el.draftInView = false;
        await settled(el);
        const bar = deep(el, ".dbar");
        expect(bar?.textContent).toContain("2/6 zakresów");
        expect(bar?.textContent).toContain("Zatwierdź");
        el.selection = new Set([3]);
        await settled(el);
        expect(deep(el, ".dbar")).toBeNull();
    });
});

describe("plan reasons (D-078)", () => {
    it("formats prices and the sale time of a hold", async () => {
        const { reasonText } = await import("./schedule-auto");
        const hour = {
            start: "2026-11-07T13:00:00Z",
            action: "hold",
            reason: "hold_for_sale",
            reason_params: { at: "2026-11-07T16:00:00Z", sell: 1.7482 },
        } as unknown as Parameters<typeof reasonText>[0];
        expect(reasonText(hour, () => "17:00")).toBe(
            "Trzymam energię w baterii na sprzedaż o 17:00 po 1,75 zł/kWh.",
        );
        const wear = { ...hour, reason: "hold_wear", reason_params: { buy: 0.5858, wear: 0.1 } };
        expect(reasonText(wear)).toContain("przy 0,59 zł/kWh");
        expect(reasonText(wear)).toContain("(straty i zużycie: 0,10 zł/kWh)");
    });
});

describe("AUTO preview in Manual (D-125)", () => {
    it("shows the AUTO line, loads the plan into the draft and undoes it", async () => {
        const { el, calls } = await mount();
        await vi.waitFor(() => expect(el.preview?.status).toBe("ok"));
        await el.updateComplete;
        const estimate = root(el).querySelector("voltems-schedule-estimate") as HTMLElement & {
            updateComplete: Promise<void>;
        };
        await estimate.updateComplete;
        const line = (estimate.shadowRoot?.textContent ?? "").replace(/\s+/g, " ");
        expect(line).toMatch(/AUTO: \+34[,.]10 zł/);
        expect(line).toMatch(/\(o 5[,.]28 zł więcej niż szkic\)/);

        const before = el.view?.draft.map((h) => h.mode);
        await (el as unknown as { loadPreview: () => Promise<void> }).loadPreview();
        const saves = calls.filter((c) => c.type === "voltems/schedule/save");
        expect(saves.at(-1)?.hours).toEqual(el.preview?.schedule);
        expect(el.undoDraft?.map((h) => h.mode)).toEqual(before);
        await settled(el);
        expect(deepText(el)).toContain("Cofnij wczytanie AUTO");

        await (el as unknown as { undoLoad: () => Promise<void> }).undoLoad();
        expect(el.view?.draft.map((h) => h.mode)).toEqual(before);
        expect(el.undoDraft).toBeUndefined();
    });

    it("reading the inverter or discarding the draft can be undone (review 20.12, 5.8)", async () => {
        const { el, calls } = await mount();
        const before = el.view?.draft.map((h) => ({ ...h }));
        await (el as unknown as { reset: (s: string) => Promise<boolean> }).reset("inverter");
        expect(calls.some((c) => c.type === "voltems/schedule/reset")).toBe(true);
        expect(el.undoDraft).toEqual(before);
        await settled(el);
        const undo = [
            ...(deep(el, ".draft")?.shadowRoot?.querySelectorAll<HTMLButtonElement>(
                ".actions .btn",
            ) ?? []),
        ].find((b) => b.textContent?.includes("Cofnij wczytanie z falownika"));
        expect(undo).toBeDefined();
        undo?.click();
        await vi.waitFor(() => expect(el.undoDraft).toBeUndefined());
        expect(calls.filter((c) => c.type === "voltems/schedule/save").at(-1)?.hours).toEqual(
            before,
        );
    });

    it("asks nothing with the preview off", async () => {
        localStorage.setItem("voltems.schedule.autoPreview", "0");
        try {
            const { calls } = await mount();
            expect(calls.some((c) => c.type === "voltems/auto/preview")).toBe(false);
        } finally {
            localStorage.removeItem("voltems.schedule.autoPreview");
        }
    });
});

describe("AUTO preview diffs (D-125)", () => {
    const base = {
        mode: "normal",
        tou_soc: 20,
    } as unknown as import("../types/schedule").HourSetting;
    const day = (changes: Record<number, Partial<typeof base>>) =>
        Array.from({ length: 24 }, (_, h) => ({ ...base, ...(changes[h] ?? {}) }));

    it("merges consecutive equal differences and keeps different ones apart", () => {
        const draft = day({});
        const auto = day({
            10: { tou_soc: 80 },
            11: { tou_soc: 80 },
            16: { mode: "sell", tou_soc: 40 },
            17: { mode: "sell", tou_soc: 40 },
            18: { mode: "sell", tou_soc: 25 },
        });
        const diffs = previewDiffs(draft, auto);
        expect(diffs.map((d) => [d.from, d.to])).toEqual([
            [10, 12],
            [16, 18],
            [18, 19],
        ]);
        expect(diffs[1]?.auto.mode).toBe("sell");
    });

    it("is empty when AUTO plans the draft", () => {
        expect(previewDiffs(day({}), day({}))).toEqual([]);
    });
});

describe("AUTO line states (18.11)", () => {
    const hour = {
        mode: "normal",
        tou_soc: 20,
    } as unknown as import("../types/schedule").HourSetting;
    const draft = Array.from({ length: 24 }, () => ({ ...hour }));
    const preview = (gain: number, schedule = draft) =>
        ({
            status: "ok",
            schedule,
            hysteresis_pln: 0.2,
            estimate: { gain },
        }) as unknown as import("../lib/auto-preview").AutoPreview;

    it("says the draft is AUTO's plan when they match", () => {
        expect(previewSummary(preview(4.81), 4.8, draft)?.state).toBe("same");
    });

    it("hides a gain below the replan threshold", () => {
        const other = draft.map((h, i) => (i === 3 ? { ...h, tou_soc: 50 } : h));
        expect(previewSummary(preview(4.81, other), 4.8, draft)).toEqual({
            state: "no_better",
            threshold: 0.2,
        });
        expect(previewSummary(preview(5.5, other), 4.8, draft)?.state).toBe("ok");
    });
});
