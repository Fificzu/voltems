/**
 * The panel frame of the simulator (D-148): the real VoltEMS panel, a fake Home Assistant and the
 * Python worker. The bar on the parent page sends the configuration; this frame fetches live
 * data, configures the simulator and answers the panel. Commands Python does not handle (control,
 * ToU snapshots, log, backups, notifications) go to the UI preview's mocks; the lived week
 * (statistics, plan vs reality, AUTO review) comes only from Python.
 */
import {
    CommandError,
    createFakeHass,
    type Message,
    mountPanel,
} from "../../../frontend/preview/fake-hass";
import { ScheduleMock } from "../../../frontend/preview/schedule-mock";
import { SettingsMock } from "../../../frontend/preview/settings-mock";
import type { VoltemsPayload } from "../../../frontend/src/types/payload";
import { fetchAll, warsawDay } from "./data";
import type {
    FrameMessage,
    PageMessage,
    SimConfig,
    WorkerRequest,
    WorkerResponse,
} from "./protocol";

const TICK_MS = 60_000;
/** Answered from the simulated week only: a mock week would contradict the panel's other tabs. */
const WEEK_COMMANDS: ReadonlySet<string> = new Set([
    "voltems/stats/get",
    "voltems/auto/history",
    "voltems/auto/review",
]);
/** The worker could not start Python: every request fails, the page says why. */
let bootFailed: string | undefined;
const NARROW_PX = 870;

// ── the Python worker ────────────────────────────────────────────────

const worker = new Worker(new URL("./worker.ts", import.meta.url), { type: "module" });
const pending = new Map<number, { resolve: (v: string) => void; reject: (e: Error) => void }>();
let nextId = 1;

worker.addEventListener("message", (event: MessageEvent<WorkerResponse>) => {
    const msg = event.data;
    if ("kind" in msg) {
        if (msg.stage === "python")
            toPage({ type: "sim/status", stage: "python", progress: msg.progress });
        if (msg.stage === "error") {
            bootFailed = msg.detail;
            toPage({ type: "sim/status", stage: "error", detail: msg.detail });
        }
        return;
    }
    const waiting = pending.get(msg.id);
    pending.delete(msg.id);
    if (!waiting) return;
    if (msg.ok) waiting.resolve(msg.value);
    else waiting.reject(new Error(msg.error));
});

type Request =
    | { kind: "configure"; config: string; data: string | null; now: string; today: string }
    | { kind: "handle"; message: string }
    | { kind: "subscribe" }
    | { kind: "config" };

function call(request: Request): Promise<string> {
    const id = nextId++;
    return new Promise((resolve, reject) => {
        pending.set(id, { resolve, reject });
        worker.postMessage({ id, ...request } as WorkerRequest);
    });
}

// ── talking to the page ──────────────────────────────────────────────

function toPage(message: FrameMessage): void {
    window.parent.postMessage(message, window.location.origin);
}

function status(stage: "python" | "data" | "plan" | "ready" | "error", detail?: string): void {
    toPage({ type: "sim/status", stage, ...(detail ? { detail } : {}) });
}

// ── the panel's backend ──────────────────────────────────────────────

const schedule = new ScheduleMock();
// A simulator is for trying things: control starts on, nothing reaches an inverter.
schedule.startControlled();
const settings = new SettingsMock();
let push: ((payload: VoltemsPayload) => void) | undefined;
let configured = false;

let mode: "manual" | "auto" = "auto";

async function pushSnapshot(): Promise<void> {
    if (!push || !configured) return;
    const payload = JSON.parse(await call({ kind: "subscribe" })) as VoltemsPayload;
    if (payload.configured) {
        mode = payload.mode === "manual" ? "manual" : "auto";
        // Control lives in the mock (Python has no inverter): the header and cards follow it.
        payload.control_enabled = schedule.controlEnabled;
    }
    push(payload);
}

/** Control commands go to the mock; a send also marks the schedule as set in the simulation. */
async function control(msg: Message): Promise<unknown> {
    const result = schedule.handle(msg) as { status?: string };
    if (msg.type === "voltems/control/send" && result.status === "committed") {
        await call({
            kind: "handle",
            message: JSON.stringify({
                type: "voltems/schedule/mark_applied",
                source: mode === "auto" ? "auto" : "draft",
            }),
        });
    }
    void pushSnapshot();
    return result;
}

async function route(msg: Message): Promise<unknown> {
    if (configured) {
        const answer = JSON.parse(await call({ kind: "handle", message: JSON.stringify(msg) })) as
            | { ok: true; result: unknown }
            | { ok: false; code: string; message: string }
            | { unhandled: true };
        if ("ok" in answer) {
            if (!answer.ok) throw new CommandError(answer.code, answer.message);
            if (/\/(mode|settings|save|reset|mark_applied)$/.test(msg.type)) void pushSnapshot();
            // The panel's battery, tariff or installation form changed the simulation: the bar
            // follows (the frame's copy of the configuration too).
            if (/^voltems\/settings\/(battery|tariff|installation)$/.test(msg.type)) {
                queue(syncConfig);
                void pushSnapshot();
            }
            return answer.result;
        }
    }
    if (/^voltems\/control\/(enable|disable|send)$/.test(msg.type)) return control(msg);
    if (WEEK_COMMANDS.has(msg.type)) {
        throw new CommandError("not_configured", "VoltEMS is not configured");
    }
    if (msg.type.startsWith("voltems/settings/") || msg.type.startsWith("voltems/rhythm/")) {
        return settings.handle(msg);
    }
    return schedule.handle(msg);
}

// ── configuration ────────────────────────────────────────────────────

let current: Partial<SimConfig> = {};
let roofKey = "";
let data: string | null = null;
let busy: Promise<void> = Promise.resolve();
let notes: { fallbackPrices: boolean; noWeather: boolean; noTomorrow: boolean } = {
    fallbackPrices: false,
    noWeather: false,
    noTomorrow: false,
};
/** The clock moved by the visitor; null = now (the clock runs). */
let override: Date | null = null;

async function configure(config: Partial<SimConfig>, reset = false): Promise<void> {
    current = reset ? { house: config.house ?? "heat_pump_evening" } : { ...current, ...config };
    const real = new Date();
    const now = override ?? real;
    const roof = {
        latitude: current.latitude ?? 52.4,
        longitude: current.longitude ?? 16.9,
        tilt: current.tilt ?? 35,
        azimuth: current.azimuth ?? 0,
    };
    const key = JSON.stringify(roof);
    if (data === null || key !== roofKey) {
        status("data");
        const fetched = await fetchAll(roof, real);
        data = JSON.stringify(fetched.data);
        roofKey = key;
        notes = {
            fallbackPrices: fetched.fallbackPrices,
            noWeather: fetched.noWeather,
            noTomorrow: fetched.noTomorrow,
        };
        toPage({ type: "sim/status", stage: "plan", ...notes });
    } else {
        status("plan");
    }
    const result = JSON.parse(
        await call({
            kind: "configure",
            config: JSON.stringify(current),
            data,
            now: now.toISOString(),
            today: warsawDay(real),
        }),
    ) as { ok: true; config: SimConfig } | { ok: false; field: string };
    if (!result.ok) {
        toPage({ type: "sim/invalid", field: result.field });
        status("ready");
        return;
    }
    current = result.config;
    toPage({ type: "sim/config", config: result.config });
    if (!configured) {
        configured = true;
        mount();
    }
    await pushSnapshot();
    toPage({ type: "sim/status", stage: "ready", ...notes });
}

async function syncConfig(): Promise<void> {
    const result = JSON.parse(await call({ kind: "config" })) as
        | { ok: true; config: SimConfig }
        | { ok: false };
    if (!result.ok) return;
    current = result.config;
    toPage({ type: "sim/config", config: result.config });
}

function queue(task: () => Promise<void>): void {
    busy = busy
        .then(task)
        .catch((err: unknown) =>
            status("error", bootFailed ?? String(err instanceof Error ? err.message : err)),
        );
}

window.addEventListener("message", (event: MessageEvent<PageMessage>) => {
    if (event.origin !== window.location.origin) return;
    const msg = event.data;
    if (msg.type === "sim/configure") queue(() => configure(msg.config, msg.reset === true));
    if (msg.type === "sim/theme") setTheme(msg.dark);
    if (msg.type === "sim/time") {
        override = msg.at === null ? null : new Date(msg.at);
        queue(() => configure({}));
    }
    if (msg.type === "sim/products") {
        queue(async () => {
            const products = await route({ type: "voltems/settings/products", osd: msg.osd });
            toPage({ type: "sim/products", osd: msg.osd, products: products as never });
        });
    }
});

// The clock moves on: once a minute the day is played up to the new now.
setInterval(() => {
    if (configured && override === null) queue(() => configure({}));
}, TICK_MS);

// ── the panel ────────────────────────────────────────────────────────

let panelRef: ReturnType<typeof mountPanel> | undefined;

/** Follow the page's theme switch (the panel's "auto" theme reads HA's dark mode). */
function setTheme(dark: boolean): void {
    document.documentElement.dataset.theme = dark ? "dark" : "light";
    const panel = panelRef;
    if (panel?.hass) panel.hass = { ...panel.hass, themes: { darkMode: dark } };
}

function mount(): void {
    const params = new URLSearchParams(location.search);
    const hass = createFakeHass({
        dark: params.get("theme") !== "light",
        route,
        onSubscribe: (callback) => {
            push = callback;
            void pushSnapshot();
        },
    });
    document.getElementById("loading")?.remove();
    const panel = mountPanel(hass, {
        narrow: window.innerWidth < NARROW_PX,
        view: params.get("view") ?? "",
        config: { version: __VOLTEMS_VERSION__, dev: false, demo: true },
    });
    panelRef = panel;
    window.addEventListener("resize", () => {
        panel.narrow = window.innerWidth < NARROW_PX;
    });
}

toPage({ type: "sim/ready" });
