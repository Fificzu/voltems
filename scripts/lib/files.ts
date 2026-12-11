import { createHash } from "node:crypto";
import { readdir, readFile } from "node:fs/promises";
import { join, relative, sep } from "node:path";

/** Relative POSIX path -> sha256 hex. */
export type FileManifest = Record<string, string>;

export const MANIFEST_FILE = ".deploy-manifest.json";
/** Must match const.DEV_MARKER inside const.FRONTEND_DIR on the Python side. */
export const DEV_MARKER = "frontend/.dev";

const EXCLUDED_DIRS = new Set(["__pycache__"]);
const EXCLUDED_FILES = new Set([".DS_Store", ".gitkeep", ".dev", MANIFEST_FILE]);

function isExcluded(name: string): boolean {
    return EXCLUDED_FILES.has(name) || name.endsWith(".pyc");
}

/** Hash every deployable file under `root`. */
export async function buildManifest(root: string): Promise<FileManifest> {
    const manifest: FileManifest = {};
    const entries = await readdir(root, { recursive: true, withFileTypes: true });
    for (const entry of entries) {
        if (!entry.isFile() || isExcluded(entry.name)) continue;
        const abs = join(entry.parentPath, entry.name);
        const rel = relative(root, abs).split(sep).join("/");
        if (rel.split("/").some((part) => EXCLUDED_DIRS.has(part))) continue;
        manifest[rel] = createHash("sha256")
            .update(await readFile(abs))
            .digest("hex");
    }
    return Object.fromEntries(Object.entries(manifest).sort(([a], [b]) => a.localeCompare(b)));
}

export interface ManifestDiff {
    changed: string[];
    removed: string[];
}

export function diffManifests(previous: FileManifest, current: FileManifest): ManifestDiff {
    return {
        changed: Object.keys(current).filter((path) => previous[path] !== current[path]),
        removed: Object.keys(previous).filter((path) => !(path in current)),
    };
}

/**
 * Everything outside the panel bundle is only loaded by HA at startup: Python code, manifest,
 * translations and data files such as the tariff catalog (cached for the whole HA run).
 */
export function needsRestart(paths: readonly string[]): boolean {
    return paths.some((path) => !path.startsWith("frontend/"));
}

export function touchesBundle(paths: readonly string[]): boolean {
    return paths.some((path) => path.startsWith("frontend/"));
}
