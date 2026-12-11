/**
 * voltems.pl/symulator (D-148): the bar and the panel frame. The configuration lives in the URL
 * hash too, so a link reproduces a simulation.
 */
import { t } from "../i18n/i18n";
import "./bar";
import type { SimBar } from "./bar";
import { clockParts, momentOf, STEP_MIN, STEPS, stepIndex, warsawMidnight } from "./clock";
import type { FrameMessage, PageMessage, SimConfig } from "./protocol";

const DEBOUNCE_MS = 350;
const STORAGE = "voltems.sim.config";

const frame = document.querySelector<HTMLIFrameElement>("#sim-frame");
const bar = document.querySelector<SimBar>("vem-sim-bar");
const statusLine = document.querySelector<HTMLElement>("#sim-status");
const stage = document.querySelector<HTMLElement>(".sim-stage");
if (!frame || !bar || !statusLine || !stage) throw new Error("simulator page markup missing");

function toFrame(message: PageMessage): void {
    frame?.contentWindow?.postMessage(message, window.location.origin);
}

/** Configuration from the link (``#c=<base64url JSON>``), else the last one in this browser. */
function initialConfig(): Partial<SimConfig> {
    const match = /(?:^|&)c=([^&]+)/.exec(location.hash.slice(1));
    try {
        if (match?.[1]) {
            const binary = atob(match[1].replace(/-/g, "+").replace(/_/g, "/"));
            const bytes = Uint8Array.from(binary, (ch) => ch.charCodeAt(0));
            return JSON.parse(new TextDecoder().decode(bytes)) as Partial<SimConfig>;
        }
        const saved = localStorage.getItem(STORAGE);
        if (saved) return JSON.parse(saved) as Partial<SimConfig>;
    } catch {
        // a broken link or storage: start from the default house
    }
    return {};
}

function shareHash(config: SimConfig): string {
    const bytes = new TextEncoder().encode(JSON.stringify(config));
    const binary = Array.from(bytes, (b) => String.fromCharCode(b)).join("");
    return `c=${btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "")}`;
}

// ── frame src: theme follows the page ───────────────────────────────

const theme = document.documentElement.dataset.theme === "light" ? "light" : "dark";
frame.src = `/symulator/panel.html?theme=${theme}`;

// ── messages from the frame ──────────────────────────────────────────

let requestedOsd = "";

window.addEventListener("message", (event: MessageEvent<FrameMessage>) => {
    if (event.origin !== window.location.origin || event.source !== frame.contentWindow) return;
    const msg = event.data;
    switch (msg.type) {
        case "sim/ready":
            toFrame({ type: "sim/configure", config: initialConfig() });
            break;
        case "sim/config": {
            bar.config = msg.config;
            history.replaceState(null, "", `#${shareHash(msg.config)}`);
            try {
                localStorage.setItem(STORAGE, JSON.stringify(msg.config));
            } catch {
                // private mode: the link still carries it
            }
            if (msg.config.osd !== requestedOsd && !bar.products[msg.config.osd]) {
                requestedOsd = msg.config.osd;
                toFrame({ type: "sim/products", osd: msg.config.osd });
            }
            break;
        }
        case "sim/products":
            bar.products = { ...bar.products, [msg.osd]: msg.products };
            if (bar.config && !msg.products.some((p) => p.value === bar.config?.product)) {
                const first = msg.products[0];
                if (first) toFrame({ type: "sim/configure", config: { product: first.value } });
            }
            break;
        case "sim/invalid":
            bar.invalid = msg.field;
            break;
        case "sim/status": {
            const notes = [
                msg.fallbackPrices ? t("sim.status.fallback") : "",
                msg.noWeather ? t("sim.status.no_weather") : "",
                msg.noTomorrow ? t("sim.status.no_tomorrow") : "",
            ].filter(Boolean);
            const main =
                msg.stage === "error"
                    ? t("sim.status.error", { detail: msg.detail ?? "" })
                    : msg.stage === "python" && msg.progress !== undefined
                      ? t("sim.status.python_progress", { percent: Math.round(msg.progress * 100) })
                      : t(`sim.status.${msg.stage}`);
            statusLine.textContent = [main, ...notes].join(" ");
            statusLine.dataset.stage = msg.stage;
            if (msg.stage === "ready") clock.onReady();
            break;
        }
    }
});

// ── the bar ──────────────────────────────────────────────────────────

let timer: ReturnType<typeof setTimeout> | undefined;
let queued: Partial<SimConfig> = {};

bar.addEventListener("sim-change", (event: Event) => {
    const { change, reset } = (event as CustomEvent<{ change: Partial<SimConfig>; reset: boolean }>)
        .detail;
    if (bar.config) bar.config = { ...bar.config, ...change };
    if (change.osd) toFrame({ type: "sim/products", osd: change.osd });
    if (reset) {
        clearTimeout(timer);
        queued = {};
        toFrame({ type: "sim/configure", config: change, reset: true });
        return;
    }
    queued = { ...queued, ...change };
    clearTimeout(timer);
    timer = setTimeout(() => {
        toFrame({ type: "sim/configure", config: queued });
        queued = {};
    }, DEBOUNCE_MS);
});

// ── the clock: live, stepped or played over today and tomorrow ──────

const clock = (() => {
    const need = <T extends Element>(selector: string): T => {
        const el = document.querySelector<T>(selector);
        if (!el) throw new Error(`simulator clock markup missing: ${selector}`);
        return el;
    };
    const live = need<HTMLButtonElement>("#sim-live");
    const back = need<HTMLButtonElement>("#sim-back");
    const forward = need<HTMLButtonElement>("#sim-forward");
    const backHalf = need<HTMLButtonElement>("#sim-back-half");
    const forwardHalf = need<HTMLButtonElement>("#sim-forward-half");
    /** Steps in an hour (the clock moves in half hours). */
    const HOUR_STEPS = 60 / STEP_MIN;
    const play = need<HTMLButtonElement>("#sim-play");
    const slider = need<HTMLInputElement>("#sim-hour");
    const output = need<HTMLOutputElement>("#sim-clock");
    const STEP_MS = 700; // pause between played half hours
    let midnight = warsawMidnight(new Date());
    let index = stepIndex(new Date(), midnight);
    let isLive = true;
    let playing = false;
    let timer: ReturnType<typeof setTimeout> | undefined;

    live.textContent = t("sim.time.live");
    back.textContent = t("sim.time.back");
    back.setAttribute("aria-label", t("sim.time.back_label"));
    forward.textContent = t("sim.time.forward");
    forward.setAttribute("aria-label", t("sim.time.forward_label"));
    backHalf.textContent = t("sim.time.back_half");
    backHalf.setAttribute("aria-label", t("sim.time.back_half_label"));
    forwardHalf.textContent = t("sim.time.forward_half");
    forwardHalf.setAttribute("aria-label", t("sim.time.forward_half_label"));
    slider.max = String(STEPS - 1);
    slider.setAttribute("aria-label", t("sim.time.slider"));

    function render(): void {
        const moment = isLive ? new Date() : momentOf(index, midnight);
        slider.value = String(index);
        output.textContent = t("sim.time.clock", clockParts(moment));
        live.setAttribute("aria-pressed", String(isLive));
        play.textContent = playing ? t("sim.time.pause") : t("sim.time.play");
        play.setAttribute("aria-pressed", String(playing));
        back.disabled = index <= 0;
        backHalf.disabled = index <= 0;
        forward.disabled = index >= STEPS - 1;
        forwardHalf.disabled = index >= STEPS - 1;
    }

    function goTo(next: number): void {
        index = Math.min(STEPS - 1, Math.max(0, next));
        isLive = false;
        toFrame({ type: "sim/time", at: momentOf(index, midnight).toISOString() });
        render();
    }

    function stop(): void {
        playing = false;
        clearTimeout(timer);
        render();
    }

    live.addEventListener("click", () => {
        stop();
        isLive = true;
        midnight = warsawMidnight(new Date());
        index = stepIndex(new Date(), midnight);
        toFrame({ type: "sim/time", at: null });
        render();
    });
    const step = (by: number) => () => {
        stop();
        goTo(index + by);
    };
    back.addEventListener("click", step(-HOUR_STEPS));
    backHalf.addEventListener("click", step(-1));
    forwardHalf.addEventListener("click", step(1));
    forward.addEventListener("click", step(HOUR_STEPS));
    slider.addEventListener("change", () => {
        stop();
        goTo(Number(slider.value));
    });
    slider.addEventListener("input", () => {
        output.textContent = t(
            "sim.time.clock",
            clockParts(momentOf(Number(slider.value), midnight)),
        );
    });
    play.addEventListener("click", () => {
        if (playing) {
            stop();
            return;
        }
        playing = true;
        goTo(index >= STEPS - 1 ? stepIndex(new Date(), midnight) : index + 1);
    });

    render();
    return {
        /** A plan is ready: while playing, the next half hour follows after a short look. */
        onReady(): void {
            if (isLive) {
                index = stepIndex(new Date(), midnight);
                render();
                return;
            }
            if (!playing) return;
            clearTimeout(timer);
            timer = setTimeout(() => {
                if (index >= STEPS - 1) stop();
                else goTo(index + 1);
            }, STEP_MS);
        },
    };
})();

// ── theme, device and share ──────────────────────────────────────────

new MutationObserver(() => {
    toFrame({ type: "sim/theme", dark: document.documentElement.dataset.theme !== "light" });
}).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

// On a phone the panel comes first: the settings open on demand.
const settings = document.querySelector<HTMLDetailsElement>(".sim-bar");
if (settings && window.matchMedia("(max-width: 1099px)").matches) settings.open = false;

for (const button of document.querySelectorAll<HTMLButtonElement>("[data-device]")) {
    button.addEventListener("click", () => {
        stage.dataset.device = button.dataset.device ?? "desktop";
        for (const other of document.querySelectorAll<HTMLButtonElement>("[data-device]")) {
            other.setAttribute("aria-pressed", String(other === button));
        }
    });
}

document.querySelector<HTMLButtonElement>("#sim-share")?.addEventListener("click", async (e) => {
    const button = e.currentTarget as HTMLButtonElement;
    try {
        await navigator.clipboard.writeText(location.href);
        button.textContent = t("sim.shared");
        setTimeout(() => {
            button.textContent = t("sim.share");
        }, 2000);
    } catch {
        // clipboard blocked: the address bar has the link
    }
});
