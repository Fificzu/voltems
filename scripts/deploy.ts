/**
 * npm run deploy [-- --yes]
 *
 * build -> SFTP diff upload (hash manifest) -> check_config -> restart (asks first) or entry
 * reload -> check the config entry is loaded -> verify the panel -> print voltems warnings/errors
 * from HA's system log.
 * `--yes` answers the restart prompt with yes. Without a TTY the restart is skipped and
 * remembered as pending in the remote manifest, so the next deploy restarts.
 */
import { execFileSync } from "node:child_process";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { type DeployEnv, loadEnv } from "./lib/env.ts";
import {
    buildManifest,
    DEV_MARKER,
    diffManifests,
    type FileManifest,
    MANIFEST_FILE,
    needsRestart,
    touchesBundle,
} from "./lib/files.ts";
import { HaApi } from "./lib/ha-api.ts";
import { panelRegistered, voltemsLogEntries } from "./lib/ha-ws.ts";
import { log } from "./lib/log.ts";
import { confirm } from "./lib/prompt.ts";
import { Remote } from "./lib/remote.ts";
import { syncTranslations } from "./sync-translations.ts";

const INTEGRATION_DIR = fileURLToPath(new URL("../custom_components/voltems/", import.meta.url));

interface DeployState {
    files: FileManifest;
    restartPending: boolean;
}

function parseState(text: string | undefined): DeployState {
    if (text === undefined) return { files: {}, restartPending: false };
    const parsed = JSON.parse(text) as Partial<DeployState>;
    return { files: parsed.files ?? {}, restartPending: parsed.restartPending === true };
}

async function writeState(remote: Remote, state: DeployState): Promise<void> {
    await remote.put(MANIFEST_FILE, `${JSON.stringify(state, null, 2)}\n`);
}

interface UploadResult {
    state: DeployState;
    bundleChanged: boolean;
}

async function upload(remote: Remote, local: FileManifest): Promise<UploadResult> {
    const previous = parseState(await remote.readText(MANIFEST_FILE));
    const { changed, removed } = diffManifests(previous.files, local);
    const hadDevMarker = await remote.exists(DEV_MARKER);

    for (const path of changed) {
        log.info(`↑ ${path}`);
        await remote.put(path, await readFile(`${INTEGRATION_DIR}${path}`));
    }
    for (const path of removed) {
        log.info(`✗ ${path}`);
        await remote.remove(path);
    }
    if (hadDevMarker) {
        log.info(`✗ ${DEV_MARKER} (leaving dev mode)`);
        await remote.remove(DEV_MARKER);
    }

    const touched = [...changed, ...removed];
    const state: DeployState = {
        files: local,
        restartPending: previous.restartPending || needsRestart(touched),
    };
    await writeState(remote, state);

    if (touched.length === 0 && !hadDevMarker) {
        log.ok("Remote files already up to date.");
    } else {
        log.ok(`Uploaded ${changed.length}, removed ${removed.length}.`);
    }
    return { state, bundleChanged: touchesBundle(touched) || hadDevMarker };
}

async function ensureEntry(
    api: HaApi,
    restarted: boolean,
    bundleChanged: boolean,
): Promise<boolean> {
    const [entry] = await api.entries();
    if (entry === undefined) {
        // Since E1 the wizard needs user input (battery etc.), so it cannot be automated.
        log.warn(
            "No VoltEMS config entry. Add it in HA: Settings → Devices & services → Add integration → VoltEMS.",
        );
        return false;
    }
    if (bundleChanged && !restarted) {
        log.step("Reloading config entry (new panel bundle)");
        await api.reloadEntry(entry.entry_id);
    }

    const [current] = await api.entries();
    if (current?.state !== "loaded") {
        throw new Error(
            `Config entry not loaded: state=${current?.state ?? "missing"} reason=${current?.reason ?? "-"}`,
        );
    }
    log.ok(`Config entry loaded (${current.entry_id}).`);
    return true;
}

async function verify(env: DeployEnv): Promise<void> {
    if (!(await panelRegistered(env, "voltems"))) {
        throw new Error("Panel 'voltems' is not registered in HA.");
    }
    log.ok("Panel registered in the sidebar (/voltems).");

    try {
        const entries = await voltemsLogEntries(env);
        if (entries.length === 0) {
            log.ok("No voltems warnings/errors in the HA system log.");
            return;
        }
        log.step("HA system log (voltems)");
        for (const entry of entries) {
            const where = `${entry.source[0]}:${entry.source[1]}`;
            const text = `${entry.level} ${entry.name} (${where}, x${entry.count}): ${entry.message.join(" | ")}`;
            if (entry.level === "WARNING") log.warn(text);
            else log.error(text);
        }
    } catch (err) {
        log.warn(
            `Could not read HA system log: ${err instanceof Error ? err.message : String(err)}`,
        );
    }
}

async function main(): Promise<void> {
    const env = loadEnv();
    const api = new HaApi(env);
    const remote = new Remote(env);

    log.step("Sync translations");
    log.info(`pl.json -> ${(await syncTranslations()).join(", ")}`);

    log.step("Build panel");
    execFileSync("npm", ["run", "--silent", "build"], { stdio: "inherit" });

    log.step(`Upload to ${env.sshHost}:${env.remoteDir}`);
    const local = await buildManifest(INTEGRATION_DIR);
    await remote.connect();
    try {
        const { state, bundleChanged } = await upload(remote, local);

        log.step("Check HA configuration");
        const check = await api.checkConfig();
        if (check.result !== "valid") {
            throw new Error(`check_config: ${check.errors ?? "invalid"}`);
        }
        if (check.warnings) log.warn(check.warnings);
        log.ok("Configuration valid.");

        let restarted = false;
        if (state.restartPending) {
            const yes = await confirm(
                "Integration files changed (Python, manifest, translations or data). Restart Home Assistant now? " +
                    "(~1-2 min downtime, automations paused)",
            );
            if (yes) {
                log.step("Restart Home Assistant");
                await api.restart();
                await api.waitForRestart();
                await writeState(remote, { files: local, restartPending: false });
                restarted = true;
                log.ok(`HA is back (${(await api.version()).version}).`);
            } else {
                log.warn(
                    "Restart skipped. Backend changes stay inactive; next deploy will ask again.",
                );
                return;
            }
        }

        if (await ensureEntry(api, restarted, bundleChanged)) {
            await verify(env);
        }
        log.ok("Deploy finished. Refresh the panel in the browser.");
    } finally {
        await remote.end();
    }
}

main().catch((err: unknown) => {
    log.error(err instanceof Error ? err.message : String(err));
    process.exitCode = 1;
});
