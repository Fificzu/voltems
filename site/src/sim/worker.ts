/// <reference lib="webworker" />
/**
 * Python worker of the simulator (D-148): Pyodide with numpy, tzdata and the simulator's package
 * (named by its hash, so the page and its Python always match), all from /pyodide/ on our host. Requests and answers are JSON text (sim/voltems_sim/api.py).
 */
import type { PyodideAPI } from "pyodide";
import type { WorkerRequest, WorkerResponse } from "./protocol";

declare const self: DedicatedWorkerGlobalScope;

const BASE = new URL(__PYODIDE_BASE__, self.location.origin).href;

interface Simulator {
    configure(config: string, data: string | null, now: string, today: string): string;
    handle(message: string): string;
    subscribe(): string;
    config(): string;
}

function post(message: WorkerResponse): void {
    self.postMessage(message);
}

/**
 * Download the big files first, counting bytes for the progress bar; Pyodide then gets them
 * from the HTTP cache. Sizes are the raw ones, built in (the stream is decompressed).
 */
async function prefetch(): Promise<void> {
    post({ kind: "progress", stage: "python", progress: 0 });
    const files = __PYODIDE_FILES__;
    const total = Object.values(files).reduce((a, b) => a + b, 0) || 1;
    let loaded = 0;
    let reported = 0;
    await Promise.all(
        Object.keys(files).map(async (file) => {
            const response = await fetch(`${BASE}${file}`);
            if (!response.ok || !response.body) throw new Error(`${file}: HTTP ${response.status}`);
            const reader = response.body.getReader();
            for (;;) {
                const { done, value } = await reader.read();
                if (done) break;
                loaded += value.length;
                const progress = Math.min(1, loaded / total);
                if (progress - reported >= 0.02) {
                    reported = progress;
                    post({ kind: "progress", stage: "python", progress });
                }
            }
        }),
    );
}

async function boot(): Promise<Simulator> {
    await prefetch();
    const { loadPyodide } = (await import(/* @vite-ignore */ `${BASE}pyodide.mjs`)) as {
        loadPyodide: (options: { indexURL: string }) => Promise<PyodideAPI>;
    };
    const py = await loadPyodide({ indexURL: BASE });
    const [, zip] = await Promise.all([
        py.loadPackage(["numpy", "tzdata"]),
        fetch(`${BASE}${__VOLTEMS_PACKAGE__}`).then((r) => {
            if (!r.ok) throw new Error(`${__VOLTEMS_PACKAGE__}: HTTP ${r.status}`);
            return r.arrayBuffer();
        }),
    ]);
    py.unpackArchive(new Uint8Array(zip), "zip", { extractDir: "/home/pyodide" });
    const simulator = py.runPython(
        "from voltems_sim.api import Simulator\nSimulator()",
    ) as Simulator;
    post({ kind: "progress", stage: "ready" });
    return simulator;
}

const ready = boot();
ready.catch((err: unknown) => {
    post({
        kind: "progress",
        stage: "error",
        detail: String(err instanceof Error ? err.message : err),
    });
});

self.addEventListener("message", async (event: MessageEvent<WorkerRequest>) => {
    const request = event.data;
    try {
        const sim = await ready;
        const value =
            request.kind === "configure"
                ? sim.configure(request.config, request.data, request.now, request.today)
                : request.kind === "handle"
                  ? sim.handle(request.message)
                  : request.kind === "config"
                    ? sim.config()
                    : sim.subscribe();
        post({ id: request.id, ok: true, value });
    } catch (err) {
        post({
            id: request.id,
            ok: false,
            error: String(err instanceof Error ? err.message : err),
        });
    }
});
