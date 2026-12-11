/**
 * npm run screenshots
 *
 * README screenshots from the UI preview (mock data, never a real installation, D-142): start
 * `npm run preview:ui` first. Drives a headless Chrome over the DevTools protocol and writes PNGs
 * to assets/screenshots/: the main views on a phone (380 px, 2x) and on a desktop (1280 px,
 * 1.5x), dark theme, and mix.png (the desktop start with two phones in front) for the README top.
 *
 * Env: PREVIEW_URL (default http://localhost:5173/preview/), CHROME (path to Chrome).
 */
import { type ChildProcess, spawn } from "node:child_process";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const OUT = fileURLToPath(new URL("../assets/screenshots/", import.meta.url));
const PREVIEW = process.env.PREVIEW_URL ?? "http://localhost:5173/preview/";
const CHROME = process.env.CHROME ?? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const SETTLE_MS = 1500;

export type Device = "mobile" | "desktop";

export const DEVICES: Record<Device, { width: number; height: number; scale: number }> = {
    mobile: { width: 380, height: 820, scale: 2 },
    desktop: { width: 1280, height: 860, scale: 1.5 },
};

export interface Shot {
    name: string;
    view: string;
    device: Device;
    theme?: "dark" | "light";
    scenario?: string;
    /** Steps run in the page after it settles (clicks, scrolling). */
    steps?: string[];
}

/** Page helpers: find through shadow roots, click by text, scroll an element under the header. */
const HELPERS = `
window.__deep = (sel, root = document) => {
    const hit = root.querySelector(sel);
    if (hit) return hit;
    for (const el of root.querySelectorAll("*")) {
        if (el.shadowRoot) {
            const found = window.__deep(sel, el.shadowRoot);
            if (found) return found;
        }
    }
    return null;
};
window.__all = (sel, root = document, out = []) => {
    out.push(...root.querySelectorAll(sel));
    for (const el of root.querySelectorAll("*")) if (el.shadowRoot) window.__all(sel, el.shadowRoot, out);
    return out;
};
window.__click = (text) => {
    const el = window.__all("button").find((b) => b.textContent.trim().startsWith(text));
    if (!el) throw new Error("no button: " + text);
    el.click();
};
window.__show = (sel, offset = 96) => {
    const el = window.__deep(sel);
    if (!el) throw new Error("no element: " + sel);
    el.scrollIntoView({ block: "start" });
    window.scrollBy(0, -offset);
};
true;
`;

/** The main views, the same on both devices, with AUTO controlling the inverter. */
const VIEWS: Omit<Shot, "device">[] = [
    { name: "start", view: "", scenario: "sunny" },
    { name: "prices", view: "prices" },
    { name: "forecast", view: "forecast" },
    { name: "schedule", view: "schedule" },
    { name: "stats", view: "stats" },
];

export const SHOTS: Shot[] = (["mobile", "desktop"] as const).flatMap((device) =>
    VIEWS.map((v) => ({ ...v, device })),
);

/** Output path of a shot, relative to assets/screenshots/. */
export function shotPath(shot: Pick<Shot, "device" | "name">): string {
    return `${shot.device}/${shot.name}.png`;
}

class Cdp {
    private seq = 0;
    private pending = new Map<number, (msg: { result?: unknown; error?: unknown }) => void>();

    private readonly ws: WebSocket;

    private constructor(ws: WebSocket) {
        this.ws = ws;
        ws.addEventListener("message", (event) => {
            const msg = JSON.parse(String(event.data)) as {
                id?: number;
                result?: unknown;
                error?: unknown;
            };
            if (msg.id !== undefined) this.pending.get(msg.id)?.(msg);
        });
    }

    static async connect(url: string): Promise<Cdp> {
        const ws = new WebSocket(url);
        await new Promise((resolve, reject) => {
            ws.addEventListener("open", resolve, { once: true });
            ws.addEventListener("error", reject, { once: true });
        });
        return new Cdp(ws);
    }

    async send<T>(method: string, params: Record<string, unknown> = {}): Promise<T> {
        const id = ++this.seq;
        const reply = await new Promise<{ result?: unknown; error?: unknown }>((resolve) => {
            this.pending.set(id, resolve);
            this.ws.send(JSON.stringify({ id, method, params }));
        });
        this.pending.delete(id);
        if (reply.error) throw new Error(`${method}: ${JSON.stringify(reply.error)}`);
        return reply.result as T;
    }

    async evaluate<T>(expression: string): Promise<T> {
        const result = await this.send<{
            result: { value?: T };
            exceptionDetails?: { exception?: { description?: string } };
        }>("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
        if (result.exceptionDetails) {
            throw new Error(result.exceptionDetails.exception?.description ?? expression);
        }
        return result.result.value as T;
    }

    close(): void {
        this.ws.close();
    }
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

async function launch(profile: string): Promise<{ chrome: ChildProcess; port: string }> {
    const chrome = spawn(CHROME, [
        "--headless=new",
        "--remote-debugging-port=0",
        `--user-data-dir=${profile}`,
        "--hide-scrollbars",
        "--no-first-run",
        "about:blank",
    ]);
    const port = await new Promise<string>((resolve, reject) => {
        const timer = setTimeout(() => reject(new Error("Chrome did not start")), 15_000);
        chrome.stderr?.on("data", (chunk: Buffer) => {
            const match = /DevTools listening on ws:\/\/[^:]+:(\d+)\//.exec(String(chunk));
            if (match?.[1]) {
                clearTimeout(timer);
                resolve(match[1]);
            }
        });
    });
    return { chrome, port };
}

/** URL of a shot in the preview. */
export function shotUrl(
    base: string,
    shot: Pick<Shot, "view" | "theme" | "scenario" | "device">,
): string {
    const url = new URL(base);
    if (shot.scenario) url.searchParams.set("scenario", shot.scenario);
    if (shot.device === "mobile") url.searchParams.set("narrow", "1");
    url.searchParams.set("mode", "auto");
    url.searchParams.set("control", "on");
    url.searchParams.set("theme", shot.theme ?? "dark");
    if (shot.view) url.searchParams.set("view", shot.view);
    return url.toString();
}

async function capture(page: Cdp, shot: Shot): Promise<string> {
    const device = DEVICES[shot.device];
    await page.send("Emulation.setDeviceMetricsOverride", {
        width: device.width,
        height: device.height,
        deviceScaleFactor: device.scale,
        mobile: shot.device === "mobile",
    });
    await page.send("Page.navigate", { url: shotUrl(PREVIEW, shot) });
    await sleep(SETTLE_MS);
    await page.evaluate(HELPERS);
    for (const step of shot.steps ?? []) {
        await page.evaluate(step);
        await sleep(800);
    }
    const { data } = await page.send<{ data: string }>("Page.captureScreenshot", {
        format: "png",
    });
    return data;
}

/** The mix: desktop start in the back, two phones in front, on the panel's dark green glow. */
export function mixHtml(desktop: string, phoneBack: string, phoneFront: string): string {
    return `<!doctype html><html><head><style>
        html, body { margin: 0; width: 1600px; height: 900px; overflow: hidden; }
        body {
            background:
                radial-gradient(900px 600px at 30% 35%, rgba(80, 227, 170, 0.20), transparent 70%),
                radial-gradient(700px 500px at 85% 80%, rgba(120, 130, 255, 0.16), transparent 70%),
                #0e1014;
            position: relative;
        }
        img { position: absolute; display: block; }
        .desktop {
            left: 56px; top: 64px; width: 1120px;
            border-radius: 14px;
            border: 1px solid rgba(255, 255, 255, 0.10);
            box-shadow: 0 30px 80px rgba(0, 0, 0, 0.55);
        }
        .phone {
            width: 290px;
            border-radius: 38px;
            border: 9px solid #08090b;
            outline: 1px solid rgba(255, 255, 255, 0.14);
            box-shadow: 0 30px 70px rgba(0, 0, 0, 0.6);
        }
        .back { left: 1000px; top: 120px; }
        .front { left: 1258px; top: 210px; }
    </style></head><body>
        <img class="desktop" src="${desktop}">
        <img class="phone back" src="${phoneBack}">
        <img class="phone front" src="${phoneFront}">
    </body></html>`;
}

async function composeMix(page: Cdp, profile: string): Promise<string> {
    const src = (path: string) => pathToFileURL(join(OUT, path)).href;
    const file = join(profile, "mix.html");
    await writeFile(
        file,
        mixHtml(src("desktop/start.png"), src("mobile/prices.png"), src("mobile/schedule.png")),
    );
    await page.send("Emulation.setDeviceMetricsOverride", {
        width: 1600,
        height: 900,
        deviceScaleFactor: 1.5,
        mobile: false,
    });
    await page.send("Page.navigate", { url: pathToFileURL(file).href });
    await sleep(SETTLE_MS);
    const { data } = await page.send<{ data: string }>("Page.captureScreenshot", {
        format: "png",
    });
    return data;
}

async function main(): Promise<void> {
    const reachable = await fetch(PREVIEW).then(
        (r) => r.ok,
        () => false,
    );
    if (!reachable) throw new Error(`Preview not reachable at ${PREVIEW}: run npm run preview:ui`);
    const profile = await mkdtemp(join(tmpdir(), "voltems-shots-"));
    const { chrome, port } = await launch(profile);
    try {
        const target = (await (
            await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, { method: "PUT" })
        ).json()) as { webSocketDebuggerUrl: string };
        const page = await Cdp.connect(target.webSocketDebuggerUrl);
        await page.send("Page.enable");
        for (const device of Object.keys(DEVICES))
            await mkdir(join(OUT, device), { recursive: true });
        for (const shot of SHOTS) {
            const data = await capture(page, shot);
            await writeFile(join(OUT, shotPath(shot)), Buffer.from(data, "base64"));
            console.log(`✓ ${shotPath(shot)}`);
        }
        const mix = await composeMix(page, profile);
        await writeFile(join(OUT, "mix.png"), Buffer.from(mix, "base64"));
        console.log("✓ mix.png");
        page.close();
    } finally {
        const exited = new Promise((resolve) => chrome.once("exit", resolve));
        chrome.kill();
        await exited;
        await rm(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
    }
}

if (import.meta.url === `file://${process.argv[1]}`) {
    await main();
}
