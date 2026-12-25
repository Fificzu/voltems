// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from "vitest";
import { ScheduleMock } from "../../preview/schedule-mock";
import { SettingsMock } from "../../preview/settings-mock";
import type { HomeAssistant } from "../types/hass";
import type { ConfiguredPayload } from "../types/payload";
import "./view-log";
import "./view-schedule";
import "./control-card";
import "./control-send";
import "./control-advanced";
import "./schedule-list";
import "./schedule-review";
import "./settings-about";
import "./view-settings";
import "./settings-tariff";
import type { VoltemsEntityPicker } from "../components/voltems-entity-picker";
import type { VoltemsSegmented } from "../components/voltems-segmented";
import { nextQuarter, probeFieldLabel, probeResultText, verificationText } from "../lib/probe";
import type { VoltemsControlCard } from "./control-card";
import type { VoltemsControlChecklist } from "./control-checklist";
import type { VoltemsControlProbe } from "./control-probe";
import type { VoltemsControlSend } from "./control-send";
import type { VoltemsScheduleProfiles } from "./schedule-profiles";
import type { VoltemsScheduleReview } from "./schedule-review";
import { snapshotSlots, type VoltemsScheduleSnapshots } from "./schedule-snapshots";
import type { VoltemsSettingsAuto } from "./settings-auto";
import type { VoltemsSettingsBattery } from "./settings-battery";
import type { VoltemsSettingsFullCharge } from "./settings-full-charge";
import type { VoltemsSettingsHeating } from "./settings-heating";
import { candidateLabel, sortCandidates, type VoltemsSettingsTariff } from "./settings-tariff";
import type { VoltemsViewLog } from "./view-log";
import type { VoltemsViewSchedule } from "./view-schedule";
import type { VoltemsViewSettings } from "./view-settings";

function payload(mode: "manual" | "auto"): ConfiguredPayload {
    return {
        v: 1,
        configured: true,
        version: __VOLTEMS_VERSION__,
        status: "ok",
        issues: [],
        features: { read: true, tou: true, control: true },
        mode,
        control_enabled: false,
        battery: { capacity_kwh: 30, reserve_soc: 20, soc_min: 15 },
        state: null,
        today: null,
        tou: { revision: 1, status: "no_expected" },
        auto: { mode, revision: 1, error: null },
    } as unknown as ConfiguredPayload;
}

function hassWith(
    mock: ScheduleMock,
    calls: { type: string; [k: string]: unknown }[],
): HomeAssistant {
    return {
        connection: {
            sendMessagePromise: vi.fn(async (msg: { type: string; [k: string]: unknown }) => {
                calls.push(msg);
                return msg.type.startsWith("voltems/settings/")
                    ? new SettingsMock().handle(msg)
                    : mock.handle(msg);
            }),
        },
        config: { time_zone: "Europe/Warsaw" },
    } as unknown as HomeAssistant;
}

afterEach(() => {
    document.body.innerHTML = "";
});

/** Text of the settings section list (its own element since the split). */
async function listText(el: Element): Promise<string> {
    const list = el.shadowRoot?.querySelector("voltems-settings-list") as
        | (HTMLElement & { updateComplete: Promise<void> })
        | null;
    await list?.updateComplete;
    return list?.shadowRoot?.textContent ?? "";
}

describe("week review (D-102)", () => {
    it("shows the totals and every day, empty days marked as such", async () => {
        const mock = new ScheduleMock();
        const calls: { type: string; [k: string]: unknown }[] = [];
        const el = document.createElement("voltems-schedule-review") as VoltemsScheduleReview;
        el.hass = hassWith(mock, calls);
        document.body.appendChild(el);
        await vi.waitFor(() => expect(el.review).toBeTruthy());
        await el.updateComplete;
        const text = el.shadowRoot?.textContent ?? "";
        expect(text).toContain("Zmiany planu: 12");
        expect(text).toContain("Trafność prognoz: PV 85 %, zużycie 90 %");
        expect(text).toContain("lepszy ×2");
        expect(el.shadowRoot?.querySelectorAll("li").length).toBe(7);
        expect(text).toContain("brak danych");
        expect(text.toLowerCase()).not.toContain("dem");
    });
});

describe("reserve top-up marker (D-100)", () => {
    it("dims the chip, adds (i) and explains it under the list", async () => {
        const view = new ScheduleMock().view();
        const draft = view.draft.map((h, i) =>
            i === 13 ? { ...h, mode: "charge" as const, tou_soc: 20, grid_charge: true } : h,
        );
        const el = document.createElement("voltems-schedule-list") as HTMLElement & {
            view?: unknown;
            updateComplete: Promise<void>;
        };
        el.view = { ...view, draft, reserve_soc: 20 };
        document.body.appendChild(el);
        await el.updateComplete;
        const marked = el.shadowRoot?.querySelectorAll(".mode-chip.topup") ?? [];
        expect(marked.length).toBe(1);
        expect(marked[0]?.querySelector(".info")?.textContent).toBe("i");
        expect(el.shadowRoot?.querySelector(".footnote")?.textContent).toContain(
            "podtrzymanie rezerwy",
        );
    });
});

describe("draft estimate (D-117)", () => {
    it("shows the gain against Normal operation, or why there is none", async () => {
        const el = document.createElement("voltems-schedule-estimate") as HTMLElement & {
            estimate?: unknown;
            locale?: string;
            updateComplete: Promise<void>;
        };
        el.estimate = new ScheduleMock().view().estimate;
        el.locale = "pl";
        document.body.appendChild(el);
        await el.updateComplete;
        const text = (el.shadowRoot?.textContent ?? "").replace(/\s+/g, " ");
        // The card adds up: +38,00 - 29,84 = +8,16; +8,16 - (-18,62) + 2,04 = +28,82.
        expect(text).toContain("+28,82 zł");
        expect(text).toContain("względem normalnej pracy");
        expect(text).toContain("Szkic: sprzedaż +38,00 zł");
        expect(text).toContain("Szkic: zakup −29,84 zł");
        expect(text).toContain("Szkic: bilans +8,16 zł");
        expect(text).toContain("Normalna praca: bilans −18,62 zł");
        expect(text).toContain("(różnica) +2,04 zł");
        expect(text).toContain("14,8 kWh");
        expect(el.shadowRoot?.querySelector(".gain.up")).not.toBeNull();
        el.estimate = null;
        await el.updateComplete;
        expect(el.shadowRoot?.textContent).toContain("Brak szacunku");
    });
});

describe("Manual hour list prices (D-111)", () => {
    it("shows buy and sell per hour, highlighted where they decide the hour", async () => {
        const view = new ScheduleMock().view();
        const draft = view.draft.map((h, i) => (i === 18 ? { ...h, mode: "sell" as const } : h));
        const el = document.createElement("voltems-schedule-list") as HTMLElement & {
            view?: unknown;
            locale?: string;
            updateComplete: Promise<void>;
        };
        const prices = (view.prices ?? []).map((p, h) => ({ ...p, tomorrow: h < 12 }));
        el.view = { ...view, draft, prices };
        el.locale = "pl";
        document.body.appendChild(el);
        await el.updateComplete;
        const rows = [...(el.shadowRoot?.querySelectorAll(".open") ?? [])];
        expect(rows).toHaveLength(24);
        const charge = rows[0];
        expect(charge?.querySelector(".price.buy.decides")?.textContent).toBe("0,59");
        expect(charge?.querySelector(".price.sell.decides")).toBeNull();
        const sell = rows[18];
        expect(sell?.querySelector(".price.sell.decides")).not.toBeNull();
        expect(sell?.querySelector(".price.buy.decides")).toBeNull();
        const head = el.shadowRoot?.querySelector(".head")?.textContent ?? "";
        expect(head).toContain("Zakup");
        expect(el.shadowRoot?.querySelector(".price-legend")?.textContent).toContain("zł/kWh");
        // D-114: hours already gone today show tomorrow's prices, in italics, explained.
        expect(rows[0]?.querySelector(".price.buy")?.classList.contains("next-day")).toBe(true);
        expect(rows[18]?.querySelector(".price.sell")?.classList.contains("next-day")).toBe(false);
        expect(el.shadowRoot?.querySelector(".price-legend")?.textContent).toContain("Kursywą");
    });
});

describe("instruction: hourly changes note", () => {
    it("asks for manual switching only while VoltEMS does not control the inverter", async () => {
        const mock = new ScheduleMock();
        mock.handle({ type: "voltems/schedule/mark_applied" });
        const view = mock.view();
        view.instruction = {
            ...(view.instruction as NonNullable<typeof view.instruction>),
            runtime: {
                ...(view.instruction as NonNullable<typeof view.instruction>).runtime,
                changes: [{ hour: 15, set: { work_mode: "selling_first" } }],
            },
        };
        const el = document.createElement("voltems-schedule-instruction") as HTMLElement & {
            view?: unknown;
            controlOn: boolean;
            updateComplete: Promise<void>;
        };
        el.view = view;
        document.body.appendChild(el);
        await el.updateComplete;
        expect(el.shadowRoot?.textContent).toContain("przełączasz je ręcznie");
        el.controlOn = true;
        await el.updateComplete;
        const text = el.shadowRoot?.textContent ?? "";
        expect(text).not.toContain("przełączasz je ręcznie");
        expect(text).toContain("wprowadza je sam o pełnych godzinach");
        // D-116: with control on a schedule is applied only by "Wyślij do falownika".
        expect(text).not.toContain("Oznacz jako ustawione");
    });
});

describe("inverter control (D-098)", () => {
    it("send: shows why it is blocked and announces its preview", async () => {
        const mock = new ScheduleMock();
        const calls: { type: string; [k: string]: unknown }[] = [];
        const el = document.createElement("voltems-control-send") as VoltemsControlSend;
        el.hass = hassWith(mock, calls);
        const announced: unknown[] = [];
        el.addEventListener("preview-changed", (e) => announced.push((e as CustomEvent).detail));
        document.body.appendChild(el);
        await vi.waitFor(() => expect(el.preview).toBeTruthy());
        await el.updateComplete;
        const text = () => el.shadowRoot?.textContent ?? "";
        expect(text()).toContain("Zmiany do zapisania: 3 (program ToU: 2, nastawy: 1)");
        expect(text()).toContain("zablokowany w tej wersji");
        const send = el.shadowRoot?.querySelector<HTMLButtonElement>(".btn.primary");
        expect(send?.disabled).toBe(true);
        expect(announced).toEqual([el.preview]);
    });

    it("advanced: the exact service calls on demand, with a note (D-118)", async () => {
        const el = document.createElement("voltems-control-advanced") as HTMLElement & {
            preview?: unknown;
            updateComplete: Promise<void>;
        };
        el.preview = new ScheduleMock().controlPreview("send");
        document.body.appendChild(el);
        await el.updateComplete;
        expect(el.shadowRoot?.textContent).toContain("Zaawansowane");
        expect(el.shadowRoot?.textContent).toContain("dokładnie te wywołania usług HA");
        expect(el.shadowRoot?.querySelector("voltems-write-preview")).toBeNull();
        el.shadowRoot?.querySelector<HTMLButtonElement>(".btn")?.click();
        await el.updateComplete;
        const preview = el.shadowRoot?.querySelector("voltems-write-preview") as unknown as
            | (HTMLElement & { updateComplete: Promise<void> })
            | null;
        await preview?.updateComplete;
        const exact = preview?.shadowRoot?.textContent ?? "";
        expect(exact).toContain("select.deye_prog2_time: 6:00 → 5:00");
        expect(exact).toContain(
            'select.select_option {"entity_id":"select.deye_prog2_time","option":"5:00"}',
        );
    });

    it("send: a result reads as words, a failure stands out", async () => {
        const el = document.createElement("voltems-control-send") as VoltemsControlSend;
        document.body.appendChild(el);
        el.preview = new ScheduleMock().controlPreview("send");
        el.result = {
            status: "rolled_back",
            tou: "rolled_back",
            tou_written: 2,
            tou_reason: "readback_timeout",
        };
        await el.updateComplete;
        const note = el.shadowRoot?.querySelector(".note.warn");
        expect(note?.textContent).toContain(
            "Program ToU: nieudane, wycofano zapisane pola (falownik nie potwierdził zapisu w czasie)",
        );
        expect(note?.textContent).not.toContain("readback_timeout");
        expect(note?.textContent).not.toContain("Sunsynk");
        el.result = {
            status: "rolled_back",
            tou: "rolled_back",
            tou_written: 2,
            tou_reason: "time_window_stale",
        };
        await el.updateComplete;
        const stale = el.shadowRoot?.querySelector(".note.warn")?.textContent ?? "";
        expect(stale).toContain("(dodatek falownika nie podał nowego zakresu godzin)");
        expect(stale).toContain("Uruchom ponownie dodatek Sunsynk");
        el.result = {
            status: "rolled_back",
            tou: "rolled_back",
            tou_written: 1,
            tou_reason: "write_reverted",
        };
        await el.updateComplete;
        const reverted = el.shadowRoot?.querySelector(".note.warn")?.textContent ?? "";
        expect(reverted).toContain("(falownik nie utrzymał zapisanej wartości)");
        expect(reverted).not.toContain("Uruchom ponownie dodatek Sunsynk");
        el.result = {
            status: "committed",
            tou: "committed",
            tou_written: 3,
            runtime: "applied",
            runtime_written: 1,
        };
        await el.updateComplete;
        const ok = el.shadowRoot?.querySelector(".note.ok")?.textContent ?? "";
        expect(ok).toContain("Program ToU: zapisano (pól: 3)");
        expect(ok).toContain("Nastawy globalne: ustawiono (pól: 1)");
    });

    it("card: the checklist shows every item and the locked button", async () => {
        const mock = new ScheduleMock();
        const calls: { type: string; [k: string]: unknown }[] = [];
        const el = document.createElement("voltems-control-card") as VoltemsControlCard;
        el.hass = hassWith(mock, calls);
        document.body.appendChild(el);
        const list = await checklistOf(el);
        const text = list.shadowRoot?.textContent ?? "";
        expect(text).toContain("Przed włączeniem sterowania");
        expect(text).toContain("jeszcze 6 min");
        expect(text).toContain("Zapisów w podglądzie wysyłki: 3");
        expect(text).toContain("brak; zrób kopię poniżej");
        expect(list.shadowRoot?.querySelectorAll("li.red").length).toBe(3);
        await el.updateComplete;
        const button = el.shadowRoot?.querySelector<HTMLButtonElement>(".btn.primary");
        expect(button?.disabled).toBe(true);
        expect(button?.textContent).toContain("zablokowane w tej wersji");
        expect(calls.map((c) => c.type)).not.toContain("voltems/control/enable");
    });

    it("checklist: manual items are confirmed for the day, then the button unlocks", async () => {
        const mock = new ScheduleMock();
        mock.unlocked = true;
        mock.quietLeft = 0;
        mock.snapshots = [mock.snapshot("ustawienia przed przejęciem")];
        const calls: { type: string; [k: string]: unknown }[] = [];
        const el = document.createElement("voltems-control-card") as VoltemsControlCard;
        el.hass = hassWith(mock, calls);
        document.body.appendChild(el);
        const list = await checklistOf(el);
        const boxes = [
            ...(list.shadowRoot?.querySelectorAll<HTMLInputElement>("input[type=checkbox]") ?? []),
        ];
        expect(boxes).toHaveLength(2);
        expect(el.ready).toBe(false);
        for (const box of boxes) {
            box.checked = true;
            box.dispatchEvent(new Event("change"));
        }
        await vi.waitFor(() => expect(el.ready).toBe(true));
        expect(calls.filter((c) => c.type === "voltems/control/confirm")).toEqual([
            { type: "voltems/control/confirm", item: "proxmox_snapshot", confirmed: true },
            { type: "voltems/control/confirm", item: "present", confirmed: true },
        ]);
        await el.updateComplete;
        const button = el.shadowRoot?.querySelector<HTMLButtonElement>(".btn.primary");
        expect(button?.disabled).toBe(false);
        expect(button?.textContent).not.toContain("zablokowane");
        expect(list.shadowRoot?.textContent).toContain("Wszystko gotowe");
        button?.click();
        await vi.waitFor(() =>
            expect(calls.map((c) => c.type)).toContain("voltems/control/enable"),
        );
    });
});

describe("test write of one field (D-106)", () => {
    it("shows the exact write and restore calls and why it is blocked", async () => {
        const mock = new ScheduleMock();
        const calls: { type: string; [k: string]: unknown }[] = [];
        const el = document.createElement("voltems-control-probe") as VoltemsControlProbe;
        el.hass = hassWith(mock, calls);
        document.body.appendChild(el);
        await el.updateComplete;
        el.shadowRoot?.querySelector<HTMLButtonElement>(".box .btn")?.click();
        await vi.waitFor(() => expect(el.preview?.plan).toBeTruthy());
        await el.updateComplete;
        expect(el.field).toBe("prog1_capacity");
        expect(el.value).toBe(25); // next to the current 20, never the same
        el.value = 35;
        el.hold = 0;
        await (el as unknown as { refresh(): Promise<void> }).refresh();
        await el.updateComplete;
        const text = el.shadowRoot?.textContent ?? "";
        expect(text).toContain("Zapis: 35");
        expect(text).toContain("Przywrócenie: 20");
        expect(text).toContain(
            'number.set_value {"entity_id":"number.deye_prog1_capacity","value":35}',
        );
        expect(text).toContain("zablokowany w tej wersji");
        const confirm = [
            ...(el.shadowRoot?.querySelectorAll<HTMLButtonElement>(".btn.primary") ?? []),
        ].at(-1);
        expect(confirm?.disabled).toBe(true);
        expect(calls.map((c) => c.type)).not.toContain("voltems/control/probe");
    });

    it("words: a failed restore stands out with what to set by hand", () => {
        expect(
            probeResultText({
                status: "failed",
                field: "prog1_capacity",
                before: 20,
                after: 35,
                reason: "sink_error",
            }),
        ).toBe(
            "Program 1: SOC: nie udało się przywrócić 20 (usługa HA zwróciła błąd). W falowniku może być 35: ustaw 20 ręcznie i sprawdź falownik!",
        );
        expect(probeFieldLabel("export_limit_power")).toBe("Limit eksportu");
        expect(probeFieldLabel("prog2_time")).toBe("Program 2: start");
    });

    it("time entities: the proposed value is the next quarter, wrapping at midnight (D-158)", () => {
        expect(nextQuarter("05:30:00")).toBe("05:45");
        expect(nextQuarter("23:50:00")).toBe("00:05");
        expect(nextQuarter(null)).toBe("00:15");
    });

    it("experimental preset: says which kinds of fields still need a test write (D-158)", () => {
        expect(verificationText(undefined)).toBe("");
        expect(verificationText({ experimental: false, missing: [] })).toBe("");
        expect(verificationText({ experimental: true, missing: ["time", "switch"] })).toContain(
            "Brakuje: godzina (start programu), przełącznik (np. eksport PV).",
        );
        expect(verificationText({ experimental: true, missing: [] })).toContain(
            "Wysyłka odblokowana",
        );
    });
});

async function checklistOf(card: VoltemsControlCard): Promise<VoltemsControlChecklist> {
    await card.updateComplete;
    const list = card.shadowRoot?.querySelector(
        "voltems-control-checklist",
    ) as VoltemsControlChecklist | null;
    if (!list) throw new Error("no checklist");
    await vi.waitFor(() => expect(list.checklist).toBeTruthy());
    await list.updateComplete;
    return list;
}

describe("inverter snapshots (D-094)", () => {
    it("saves a copy and shows its slots and controls", async () => {
        const mock = new ScheduleMock();
        const calls: { type: string; [k: string]: unknown }[] = [];
        const el = document.createElement("voltems-schedule-snapshots") as VoltemsScheduleSnapshots;
        el.hass = hassWith(mock, calls);
        document.body.appendChild(el);
        await vi.waitFor(() => expect(el.list).toEqual([]));
        el.label = "ustawienia przed przejęciem";
        await el.updateComplete;
        el.shadowRoot?.querySelector<HTMLButtonElement>(".btn.primary")?.click();
        await vi.waitFor(() => expect(el.list?.length).toBe(1));
        await el.updateComplete;
        expect(calls.at(-1)).toEqual({
            type: "voltems/tou/snapshot",
            label: "ustawienia przed przejęciem",
        });
        const text = el.shadowRoot?.textContent ?? "";
        expect(text).toContain("ustawienia przed przejęciem");
        expect(text).toContain("pełna");
        expect(el.shadowRoot?.querySelector("voltems-tou-table")).not.toBeNull();
        expect(el.label).toBe("");
    });

    it("a failed save keeps the label and reports no copy (review 20.12, 5.11)", async () => {
        const mock = new ScheduleMock();
        const calls: { type: string; [k: string]: unknown }[] = [];
        const hass = hassWith(mock, calls);
        const real = hass.connection.sendMessagePromise.bind(hass.connection);
        hass.connection.sendMessagePromise = (async (msg: { type: string }) => {
            if (msg.type === "voltems/tou/snapshot") throw new Error("offline");
            return real(msg);
        }) as typeof hass.connection.sendMessagePromise;
        const el = document.createElement("voltems-schedule-snapshots") as VoltemsScheduleSnapshots;
        el.hass = hass;
        const saved = vi.fn();
        el.addEventListener("snapshot-saved", saved);
        document.body.appendChild(el);
        await vi.waitFor(() => expect(el.list).toEqual([]));
        el.label = "przed zmianą";
        await el.updateComplete;
        el.shadowRoot?.querySelector<HTMLButtonElement>(".btn.primary")?.click();
        await vi.waitFor(() =>
            expect(el.shadowRoot?.querySelector(".action-error")).not.toBeNull(),
        );
        expect(el.label).toBe("przed zmianą");
        expect(saved).not.toHaveBeenCalled();
    });

    it("needs every slot field to show the program", () => {
        const values = Object.fromEntries(
            [1, 2, 3, 4, 5, 6].flatMap((n) => [
                [`prog${n}_time`, `${n}:00`],
                [`prog${n}_capacity`, 20],
                [`prog${n}_power`, 5000],
                [`prog${n}_charge`, "none"],
            ]),
        );
        expect(snapshotSlots(values)?.length).toBe(6);
        expect(snapshotSlots({ ...values, prog3_capacity: null })).toBeNull();
    });
});

describe("AUTO in the schedule", () => {
    it("shows the plan with the shadow-mode banner", async () => {
        const mock = new ScheduleMock();
        mock.mode = "auto";
        const calls: { type: string }[] = [];
        const el = document.createElement("voltems-view-schedule") as VoltemsViewSchedule;
        el.hass = hassWith(mock, calls);
        el.payload = payload("auto");
        document.body.appendChild(el);
        await vi.waitFor(() => expect(el.autoView?.plan).toBeTruthy());
        await el.updateComplete;
        const auto = el.shadowRoot?.querySelector("voltems-schedule-auto");
        await (auto as unknown as { updateComplete: Promise<void> }).updateComplete;
        expect(auto?.shadowRoot?.textContent).toContain("Tryb podglądu");
        const rows = [...(auto?.shadowRoot?.querySelectorAll("button.row") ?? [])];
        expect(rows.length).toBe(27);
        expect(calls.some((c) => c.type === "voltems/auto/get")).toBe(true);
        // D-111: buy and sell per hour; the price that decides the hour is highlighted.
        const head = auto?.shadowRoot?.querySelector(".row.head")?.textContent ?? "";
        expect(head).toContain("Zakup");
        expect(head).toContain("Sprzedaż");
        for (const row of rows) {
            const chip = row.querySelector(".mode-chip")?.className ?? "";
            const buy = row.querySelector(".price.buy");
            const sell = row.querySelector(".price.sell");
            expect(buy?.classList.contains("decides")).toBe(chip.includes("m-charge"));
            expect(sell?.classList.contains("decides")).toBe(chip.includes("m-sell"));
        }
        const estimated = rows.map((r) => r.querySelector(".price.sell")?.textContent ?? "");
        expect(estimated.some((text) => text.startsWith("≈"))).toBe(true);
        expect(auto?.shadowRoot?.querySelector(".price-legend")?.textContent).toContain(
            "≈ cena sprzedaży szacowana",
        );
    });

    it("shows plan vs reality in its own tab, only in AUTO (D-092)", async () => {
        const mock = new ScheduleMock();
        mock.mode = "auto";
        const calls: { type: string }[] = [];
        const el = document.createElement("voltems-view-schedule") as VoltemsViewSchedule;
        el.hass = hassWith(mock, calls);
        el.payload = payload("auto");
        document.body.appendChild(el);
        await vi.waitFor(() => expect(el.autoView?.plan).toBeTruthy());
        el.tab = "actual";
        await el.updateComplete;
        const actual = el.shadowRoot?.querySelector("voltems-schedule-actual") as unknown as
            | (HTMLElement & { updateComplete: Promise<void>; history?: unknown })
            | null;
        expect(actual).not.toBeNull();
        await vi.waitFor(() => expect(actual?.history).toBeTruthy());
        await actual?.updateComplete;
        const text = actual?.shadowRoot?.textContent ?? "";
        expect(text).toContain("Plan AUTO obowiązujący w każdej godzinie");
        expect(text).toContain("Dziś");
        // Only hours that started (the mock plan starts at the current hour).
        expect(actual?.shadowRoot?.querySelectorAll("li").length).toBe(1);
        expect(calls.some((c) => c.type === "voltems/auto/history")).toBe(true);

        el.payload = payload("manual"); // the tab exists only in AUTO
        await el.updateComplete;
        expect(el.shadowRoot?.querySelector("voltems-schedule-actual")).toBeNull();
    });
});

describe("log", () => {
    it("lists events with their translated text", async () => {
        const calls: { type: string }[] = [];
        const el = document.createElement("voltems-view-log") as VoltemsViewLog;
        el.hass = hassWith(new ScheduleMock(), calls);
        el.payload = payload("manual");
        document.body.appendChild(el);
        await vi.waitFor(() => expect(el.events?.length).toBe(2));
        await el.updateComplete;
        expect(el.shadowRoot?.textContent).toContain("Zmiana w falowniku spoza VoltEMS");
    });
});

describe("settings", () => {
    async function tariff(candidates: boolean) {
        const mock = new SettingsMock();
        const el = document.createElement("voltems-settings-tariff") as VoltemsSettingsTariff;
        el.hass = {
            connection: {
                sendMessagePromise: vi.fn(async (msg: { type: string }) =>
                    msg.type === "voltems/settings/dynamic_candidates" && !candidates
                        ? []
                        : mock.handle(msg),
                ),
            },
        } as unknown as HomeAssistant;
        el.view = (await mock.handle({
            type: "voltems/settings/get",
        })) as VoltemsSettingsTariff["view"];
        document.body.appendChild(el);
        await vi.waitFor(() => expect(el.products?.length).toBeGreaterThan(0));
        el.mode = "dynamic";
        await el.updateComplete;
        const save = () => el.shadowRoot?.querySelector<HTMLButtonElement>(".actions .btn.primary");
        return { el, save };
    }

    it("dynamic price: buy sensors first, sell sensors last and marked (ha_Pstryk)", () => {
        const sorted = sortCandidates([
            { entity_id: "sensor.pstryk_json_sell", name: "Pstryk Json Sell" },
            { entity_id: "sensor.pstryk_json_buy", name: "Pstryk Json Buy" },
        ]);
        expect(sorted.map((c) => c.entity_id)).toEqual([
            "sensor.pstryk_json_buy",
            "sensor.pstryk_json_sell",
        ]);
        expect(candidateLabel(sorted[0] as (typeof sorted)[0])).toBe(
            "Pstryk Json Buy (sensor.pstryk_json_buy)",
        );
        expect(candidateLabel(sorted[1] as (typeof sorted)[1])).toContain("nie do zakupu");
    });

    it("dynamic price: no price sensor in HA says so and blocks saving (17.11)", async () => {
        const { el, save } = await tariff(false);
        await vi.waitFor(() =>
            expect(el.shadowRoot?.textContent).toContain(
                "Nie znaleziono w HA encji z cenami godzinowymi",
            ),
        );
        expect(save()?.disabled).toBe(true);
    });

    it("dynamic price: the sensor is required, then the tariff product is saved with it", async () => {
        const { el, save } = await tariff(true);
        await vi.waitFor(() => expect(el.candidates.length).toBe(1));
        expect(el.shadowRoot?.textContent).toContain("Taryfa dystrybucyjna");
        expect(save()?.disabled).toBe(true);
        const draft = el.draft;
        if (!draft) throw new Error("no draft");
        el.draft = {
            ...draft,
            dynamic: { ...draft.dynamic, entity_id: "sensor.pstryk_buy_price" },
        };
        await el.updateComplete;
        expect(save()?.disabled).toBe(false);
        const saved = vi.fn();
        el.addEventListener("save", (e) => saved((e as CustomEvent).detail));
        save()?.click();
        expect(saved.mock.calls[0]?.[0]).toMatchObject({
            product: draft.product,
            dynamic: { entity_id: "sensor.pstryk_buy_price" },
        });
    });

    it("asks before enabling arbitrage, not when switching its mode", async () => {
        const el = document.createElement("voltems-settings-auto") as VoltemsSettingsAuto;
        el.settings = {
            strategy: "max_profit",
            arbitrage: "off",
            hysteresis_pln: 0.2,
            reserve_enabled: false,
            reserve_soc: 50,
            reserve_ready_hour: 0,
            storm_entity: null,
            storm_reserve_soc: 50,
        };
        document.body.appendChild(el);
        await el.updateComplete;
        const modes = () =>
            el.shadowRoot?.querySelectorAll<HTMLButtonElement>('.group [role="radio"]') ?? [];
        expect(modes().length).toBe(3);
        modes()[1]?.click(); // single window
        await el.updateComplete;
        expect(el.confirmArbitrage).toBe(true);
        expect(el.draft?.arbitrage).toBe("off"); // not before consent
        const confirm = el.shadowRoot?.querySelector<HTMLButtonElement>(
            "voltems-overlay .btn.primary",
        );
        confirm?.click();
        await el.updateComplete;
        expect(el.draft?.arbitrage).toBe("single");
        modes()[2]?.click(); // full: already consented
        await el.updateComplete;
        expect(el.confirmArbitrage).toBe(false);
        expect(el.draft?.arbitrage).toBe("full");
    });

    it("lets AUTO keep the Sell profile's threshold, only for strategies that sell (D-165)", async () => {
        const el = document.createElement("voltems-settings-auto") as VoltemsSettingsAuto;
        el.settings = {
            strategy: "max_profit",
            arbitrage: "off",
            hysteresis_pln: 0.2,
            reserve_enabled: false,
            reserve_soc: 50,
            reserve_ready_hour: 0,
            storm_entity: null,
            storm_reserve_soc: 50,
            sell_threshold: false,
        };
        document.body.appendChild(el);
        await el.updateComplete;
        const box = () =>
            [...(el.shadowRoot?.querySelectorAll<HTMLLabelElement>("label.field") ?? [])]
                .find((l) => l.textContent?.includes("próg z profilu Sprzedaż"))
                ?.querySelector<HTMLInputElement>('input[type="checkbox"]');
        const input = box();
        expect(input?.checked).toBe(false);
        if (input) {
            input.checked = true;
            input.dispatchEvent(new Event("change"));
        }
        await el.updateComplete;
        expect(el.draft?.sell_threshold).toBe(true);
        el.draft = { ...(el.draft as NonNullable<typeof el.draft>), strategy: "balanced" };
        await el.updateComplete;
        expect(box()).toBeUndefined(); // Balanced never sells
        el.remove();
    });

    it("about: version, GPL-3.0 and the repository (D-089)", async () => {
        const el = document.createElement("voltems-settings-about") as HTMLElement & {
            version?: string;
            updateComplete: Promise<void>;
        };
        el.version = "0.9.0";
        document.body.appendChild(el);
        await el.updateComplete;
        const text = el.shadowRoot?.textContent ?? "";
        expect(text).toContain("0.9.0");
        expect(text).toContain("GPL-3.0");
        expect(text).toContain("bez gwarancji");
    });

    it("saves notification settings through the backend", async () => {
        const calls: { type: string; [k: string]: unknown }[] = [];
        const el = document.createElement("voltems-view-settings") as VoltemsViewSettings;
        el.hass = hassWith(new ScheduleMock(), calls);
        el.payload = payload("manual");
        document.body.appendChild(el);
        await vi.waitFor(() => expect(el.notify).toBeDefined());
        const settings = { ...(el.notify?.settings as object), summary_hour: 7 };
        (el as unknown as { saveNotify: (e: CustomEvent) => void }).saveNotify(
            new CustomEvent("save", { detail: settings }),
        );
        await vi.waitFor(() =>
            expect(calls.some((c) => c.type === "voltems/notify/set")).toBe(true),
        );
        expect(calls.find((c) => c.type === "voltems/notify/set")?.settings).toMatchObject({
            summary_hour: 7,
        });
    });

    it("a failed notification test shows next to it, with a retry (review 20.12, 5.7)", async () => {
        const calls: { type: string; [k: string]: unknown }[] = [];
        const hass = hassWith(new ScheduleMock(), calls);
        const real = hass.connection.sendMessagePromise.bind(hass.connection);
        let fail = true;
        hass.connection.sendMessagePromise = (async (msg: { type: string }) => {
            if (msg.type === "voltems/notify/test" && fail) throw new Error("offline");
            return real(msg);
        }) as typeof hass.connection.sendMessagePromise;
        const el = document.createElement("voltems-view-settings") as VoltemsViewSettings;
        el.hass = hass;
        el.payload = payload("manual");
        el.section = "notify";
        document.body.appendChild(el);
        await vi.waitFor(() => expect(el.notify).toBeDefined());
        (el as unknown as { testNotify: () => void }).testNotify();
        await vi.waitFor(() =>
            expect(el.shadowRoot?.querySelector("voltems-card .action-error")).not.toBeNull(),
        );
        expect(el.shadowRoot?.querySelector(":scope > .note.error")).toBeNull();
        fail = false;
        el.shadowRoot?.querySelector<HTMLButtonElement>(".action-error .btn")?.click();
        await vi.waitFor(() => expect(el.shadowRoot?.querySelector(".action-error")).toBeNull());
        expect(calls.filter((c) => c.type === "voltems/notify/test")).toHaveLength(1); // the retry
        expect(el.shadowRoot?.textContent).toContain("Wysłano");
    });

    it("lists sections with summaries and saves the battery with field errors", async () => {
        const calls: { type: string; [k: string]: unknown }[] = [];
        const el = document.createElement("voltems-view-settings") as VoltemsViewSettings;
        el.hass = hassWith(new ScheduleMock(), calls);
        el.payload = payload("manual");
        document.body.appendChild(el);
        await vi.waitFor(() => expect(el.settings).toBeDefined());
        await el.updateComplete;
        const text = await listText(el);
        expect(text).toContain("30,7 kWh · rezerwa 20 %");
        expect(text).toContain("G12w · Enea");

        const save = (el as unknown as { saveBattery: (e: CustomEvent) => void }).saveBattery;
        save.call(el, new CustomEvent("save", { detail: { capacity_kwh: null, reserve_soc: 20 } }));
        await vi.waitFor(() =>
            expect(el.errors.battery).toEqual({ capacity_kwh: "invalid_capacity" }),
        );
        // The result shows next to the form's button, not at the top of the screen (10.12).
        const status = () =>
            (el as unknown as { status: { get(k: string): string } }).status.get("battery");
        expect(status()).toBe("error");
        expect(el.message).toBe("");
        save.call(el, new CustomEvent("save", { detail: { capacity_kwh: 32, reserve_soc: 20 } }));
        await vi.waitFor(() => expect(status()).toBe("saved"));
        expect(el.message).toBe("");
        expect(calls.filter((c) => c.type === "voltems/settings/battery")).toHaveLength(2);
    });

    it("battery form: the sale margin is a field and goes with the save (D-130)", async () => {
        const el = document.createElement("voltems-settings-battery") as VoltemsSettingsBattery;
        el.battery = {
            capacity_kwh: 30,
            reserve_soc: 20,
            wear_cost_pln_kwh: null,
            price_pln: 11000,
            cycles: 6000,
            sell_margin_pln_kwh: 0.3,
            deposit_auto: true,
            deposit_value: 0.8,
        };
        document.body.appendChild(el);
        await el.updateComplete;
        expect(el.shadowRoot?.textContent).toContain("Minimalny zysk ze sprzedaży z baterii");
        const inputs = [...(el.shadowRoot?.querySelectorAll<HTMLInputElement>("input") ?? [])];
        const margin = inputs.find((i) => i.value === "0,3");
        expect(margin).toBeDefined();
        if (!margin) return;
        margin.value = "0,45";
        margin.dispatchEvent(new Event("change"));
        let saved: Record<string, unknown> | undefined;
        el.addEventListener("save", (e) => {
            saved = (e as CustomEvent<Record<string, unknown>>).detail;
        });
        el.shadowRoot?.querySelector<HTMLButtonElement>(".actions .btn")?.click();
        expect(saved?.sell_margin_pln_kwh).toBe(0.45);
    });

    it("heating: suggested sources are prefilled and saved (D-133)", async () => {
        const el = document.createElement("voltems-settings-heating") as VoltemsSettingsHeating;
        el.hass = hassWith(new ScheduleMock(), []);
        el.heating = { electric: false, measure: null, forecast: null };
        document.body.appendChild(el);
        await vi.waitFor(() => expect(el.candidates).toBeDefined());
        await el.updateComplete;
        const text = el.shadowRoot?.textContent ?? "";
        expect(text).toContain("Ogrzewanie zależy od prądu");
        expect(text).toContain("Ariston Outside temp · 3,0 °C");
        const box = el.shadowRoot?.querySelector<HTMLInputElement>(".check input");
        if (!box) throw new Error("no checkbox");
        box.checked = true;
        box.dispatchEvent(new Event("change"));
        let saved: Record<string, unknown> | undefined;
        el.addEventListener("save", (e) => {
            saved = (e as CustomEvent<Record<string, unknown>>).detail;
        });
        el.shadowRoot?.querySelector<HTMLButtonElement>(".actions .btn")?.click();
        expect(saved).toEqual({
            electric: true,
            measure: "sensor.ariston_outside_temp",
            forecast: "weather.dom",
        });
    });

    it("battery form: the deposit value is by season unless typed in (D-131)", async () => {
        const el = document.createElement("voltems-settings-battery") as VoltemsSettingsBattery;
        el.battery = {
            capacity_kwh: 30,
            reserve_soc: 20,
            wear_cost_pln_kwh: null,
            price_pln: 11000,
            cycles: 6000,
            sell_margin_pln_kwh: 0.3,
            deposit_auto: true,
            deposit_value: 0.8,
        };
        document.body.appendChild(el);
        await el.updateComplete;
        const text = () => el.shadowRoot?.textContent ?? "";
        expect(text()).toContain("zima (listopad-luty) 0,8");
        expect(text()).not.toContain("Wartość depozytu (0-1)");
        const box = el.shadowRoot?.querySelector<HTMLInputElement>(".deposit input");
        if (!box) throw new Error("no deposit checkbox");
        box.checked = false;
        box.dispatchEvent(new Event("change"));
        await el.updateComplete;
        expect(text()).toContain("Wartość depozytu (0-1)");
        let saved: Record<string, unknown> | undefined;
        el.addEventListener("save", (e) => {
            saved = (e as CustomEvent<Record<string, unknown>>).detail;
        });
        el.shadowRoot?.querySelector<HTMLButtonElement>(".actions .btn")?.click();
        expect(saved?.deposit_auto).toBe(false);
        expect(saved?.deposit_value).toBe(0.8);
    });

    it("edits mode profiles and installation in Settings (D-083)", async () => {
        const calls: { type: string; [k: string]: unknown }[] = [];
        const el = document.createElement("voltems-view-settings") as VoltemsViewSettings;
        el.hass = hassWith(new ScheduleMock(), calls);
        el.payload = payload("manual");
        document.body.appendChild(el);
        await vi.waitFor(() => expect(el.schedule).toBeDefined());
        await el.updateComplete;
        expect(await listText(el)).toContain("Profile trybów");

        el.section = "profiles";
        await el.updateComplete;
        const profiles = el.shadowRoot?.querySelector<VoltemsScheduleProfiles>(
            "voltems-schedule-profiles",
        );
        expect(profiles).not.toBeNull();
        if (!profiles?.profiles) throw new Error("profiles not loaded");
        const below = () => el.shadowRoot?.querySelector<HTMLButtonElement>(".below .btn");
        await profiles.updateComplete;
        await el.updateComplete;
        expect(below()?.textContent).toContain("Zapisz wszystkie profile");

        profiles.tab = "charge";
        profiles.profiles = {
            ...profiles.profiles,
            charge: { ...profiles.profiles.charge, tou_soc: 99 },
        };
        await profiles.updateComplete;
        await el.updateComplete;
        expect([...profiles.dirtyTabs()]).toEqual(["charge"]);
        expect(
            profiles.shadowRoot?.querySelector<VoltemsSegmented>("voltems-segmented")?.options,
        ).toContainEqual({
            value: "charge",
            label: "Ładowanie",
            dot: true,
        });
        expect(el.profilesDirty).toBe(true);
        expect(below()?.disabled).toBe(false);

        below()?.click();
        await vi.waitFor(() =>
            expect(calls.some((c) => c.type === "voltems/schedule/settings")).toBe(true),
        );
        await vi.waitFor(() =>
            expect(
                (el as unknown as { status: { get(k: string): string } }).status.get("profiles"),
            ).toBe("saved"),
        );
        expect(profiles?.tab).toBe("charge"); // the user stays on the tab they saved from
    });

    it("shows the cheap-day reserve only for tariffs with cheap days (D-086)", async () => {
        const el = document.createElement("voltems-settings-auto") as VoltemsSettingsAuto;
        el.settings = {
            strategy: "max_profit",
            arbitrage: "off",
            hysteresis_pln: 0.2,
            reserve_enabled: true,
            reserve_soc: 50,
            reserve_ready_hour: 0,
            storm_entity: null,
            storm_reserve_soc: 50,
        };
        document.body.appendChild(el);
        await el.updateComplete;
        expect(el.shadowRoot?.textContent).not.toContain("Rezerwa na dni tanie");
        el.reserveAvailable = true;
        await el.updateComplete;
        const text = el.shadowRoot?.textContent ?? "";
        expect(text).toContain("Rezerwa na dni tanie");
        expect(text).toContain("Od północy");
    });

    it("full charge: how often, how long and where it stands (D-168)", async () => {
        const el = document.createElement("voltems-settings-auto") as VoltemsSettingsAuto;
        el.settings = {
            strategy: "max_profit",
            arbitrage: "off",
            hysteresis_pln: 0.2,
            reserve_enabled: false,
            reserve_soc: 50,
            reserve_ready_hour: 0,
            storm_entity: null,
            storm_reserve_soc: 50,
            full_enabled: true,
            full_days: 10,
            full_hours: 3,
        };
        el.hass = {
            config: { time_zone: "Europe/Warsaw" },
            connection: { sendMessagePromise: vi.fn(async () => ({ candidates: [] })) },
        } as unknown as HomeAssistant;
        el.fullCharge = {
            last_full: "2026-12-20T07:40:00+00:00",
            due: "2026-12-30T07:40:00+00:00",
            overdue: false,
            progress_h: 0,
        };
        el.fullPlanned = ["2026-12-30T01:00:00+00:00", "2026-12-30T04:00:00+00:00"];
        document.body.appendChild(el);
        await el.updateComplete;
        const section = el.shadowRoot?.querySelector<VoltemsSettingsFullCharge>(
            "voltems-settings-full-charge",
        );
        await section?.updateComplete;
        const text = () => section?.shadowRoot?.textContent ?? "";
        expect(text()).toContain("Ostatnie: 20.12, 08:40. Następne do: 30.12, 08:40.");
        expect(text()).toContain("W planie: 30.12, 02:00–30.12, 05:00.");
        const [days] = section?.shadowRoot?.querySelectorAll<HTMLInputElement>(".num input") ?? [];
        const type = async (value: string) => {
            if (!days) return;
            days.value = value;
            days.dispatchEvent(new Event("change"));
            await el.updateComplete;
            await section?.updateComplete;
        };
        await type("200");
        expect(el.draft?.full_days).toBe(10);
        expect(days?.value).toBe("10");
        await type("14");
        expect(el.draft?.full_days).toBe(14);
        // The deadline shown would be the saved settings', not the edited ones.
        expect(text()).not.toContain("Następne do");
        el.remove();
    });

    it("storm reserve: picks an on/off entity, then its SOC (D-146)", async () => {
        const el = document.createElement("voltems-settings-auto") as VoltemsSettingsAuto;
        const sent: unknown[] = [];
        el.hass = {
            connection: {
                sendMessagePromise: vi.fn(async (msg: unknown) => {
                    sent.push(msg);
                    return {
                        candidates: [
                            {
                                entity_id: "binary_sensor.imgw_burze",
                                name: "IMGW: burze",
                                suggested: true,
                            },
                        ],
                    };
                }),
            },
        } as unknown as HomeAssistant;
        el.settings = {
            strategy: "max_profit",
            arbitrage: "off",
            hysteresis_pln: 0.2,
            reserve_enabled: false,
            reserve_soc: 50,
            reserve_ready_hour: 0,
            storm_entity: null,
            storm_reserve_soc: 50,
        };
        document.body.appendChild(el);
        await vi.waitFor(() => expect(el.candidates?.length).toBe(1));
        expect(sent).toEqual([{ type: "voltems/auto/storm_candidates" }]);
        await el.updateComplete;
        const text = () => el.shadowRoot?.textContent ?? "";
        expect(text()).toContain("Rezerwa na burzę lub blackout");
        expect(text()).not.toContain("Rezerwa w czasie alarmu");
        const picker = el.shadowRoot?.querySelector<VoltemsEntityPicker>("voltems-entity-picker");
        await picker?.updateComplete;
        const select = picker?.shadowRoot?.querySelector("select");
        expect(select).toBeDefined();
        if (!select) return;
        select.value = "binary_sensor.imgw_burze";
        select.dispatchEvent(new Event("change"));
        await el.updateComplete;
        expect(el.draft?.storm_entity).toBe("binary_sensor.imgw_burze");
        expect(text()).toContain("Rezerwa w czasie alarmu");
    });
});
