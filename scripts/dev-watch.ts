/**
 * npm run dev
 *
 * Rebuilds the panel on every change and uploads only the bundle to HA. On start it drops the
 * `.dev` marker and reloads the config entry, which switches the panel to the uncached static
 * route; after that a plain browser refresh shows the new build. `npm run deploy` leaves dev mode.
 * Python changes are not handled here: they need `npm run deploy` (HA restart).
 */
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { build, type Plugin } from "vite";
import { loadEnv } from "./lib/env.ts";
import { DEV_MARKER } from "./lib/files.ts";
import { HaApi } from "./lib/ha-api.ts";
import { log } from "./lib/log.ts";
import { Remote } from "./lib/remote.ts";

const INTEGRATION_DIR = fileURLToPath(new URL("../custom_components/voltems/", import.meta.url));
const VITE_CONFIG = fileURLToPath(new URL("../frontend/vite.config.ts", import.meta.url));
const BUNDLE_FILES = ["frontend/voltems-panel.js", "frontend/voltems-panel.js.map"];

async function enterDevMode(remote: Remote, api: HaApi): Promise<void> {
    if (!(await remote.exists("manifest.json"))) {
        throw new Error("Integration not found on HA. Run `npm run deploy` first.");
    }
    const [entry] = await api.entries();
    if (entry === undefined) {
        throw new Error("No VoltEMS config entry. Run `npm run deploy` first.");
    }
    if (await remote.exists(DEV_MARKER)) return;

    await remote.put(DEV_MARKER, "");
    await api.reloadEntry(entry.entry_id);
    log.ok("Dev mode on (uncached panel route). Refresh the browser once.");
}

function uploadPlugin(remote: Remote): Plugin {
    let queue = Promise.resolve();
    return {
        name: "voltems-upload",
        writeBundle() {
            // Serialize uploads; a slow upload must not interleave with the next rebuild.
            queue = queue.then(async () => {
                const started = Date.now();
                try {
                    for (const rel of BUNDLE_FILES) {
                        await remote.put(rel, await readFile(`${INTEGRATION_DIR}${rel}`));
                    }
                    log.ok(`Uploaded bundle in ${Date.now() - started} ms. Refresh the panel.`);
                } catch (err) {
                    log.error(`Upload failed: ${err instanceof Error ? err.message : String(err)}`);
                }
            });
            return queue;
        },
    };
}

async function main(): Promise<void> {
    const env = loadEnv();
    const api = new HaApi(env);
    const remote = new Remote(env);

    await remote.connect();
    const shutdown = async (): Promise<void> => {
        await remote.end().catch(() => undefined);
        process.exit(0);
    };
    process.once("SIGINT", shutdown);
    process.once("SIGTERM", shutdown);

    await enterDevMode(remote, api);
    log.step("Watching frontend/src (Ctrl+C to stop)");
    await build({
        configFile: VITE_CONFIG,
        build: { watch: {} },
        plugins: [uploadPlugin(remote)],
    });
}

main().catch((err: unknown) => {
    log.error(err instanceof Error ? err.message : String(err));
    process.exitCode = 1;
});
