/**
 * npm run site:assets
 *
 * Python for the simulator (D-148), served from our own host: Pyodide's core from the pinned npm
 * package, the numpy and tzdata wheels from the Pyodide CDN (checked against the sha256 in
 * pyodide-lock.json) and the simulator's Python package (the integration's pure modules and the
 * simulator backend, `sim/pack.py`), named by its content (`voltems-<sha256 prefix>.zip`) so a
 * cache can keep it forever and a new build never meets an old package. Everything lives in
 * site/public/pyodide/<Pyodide version>/, so all of it is cacheable forever: a new Pyodide is a
 * new directory. manifest.json there (package name, sizes of the big files) is read by
 * vite.config.ts into the site's bundle. Not in git; the Docker build runs this too.
 *
 * Env: PYTHON (default "python3") runs sim/pack.py; it needs only the standard library.
 */
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import {
    copyFileSync,
    existsSync,
    mkdirSync,
    readdirSync,
    readFileSync,
    renameSync,
    rmSync,
    statSync,
    writeFileSync,
} from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("../../", import.meta.url));
const SOURCE = join(ROOT, "node_modules", "pyodide");
const PYODIDE = join(ROOT, "site", "public", "pyodide");
export const CORE = [
    "pyodide.mjs",
    "pyodide.asm.mjs",
    "pyodide.asm.wasm",
    "python_stdlib.zip",
    "pyodide-lock.json",
];
export const PACKAGES = ["numpy", "tzdata"];

interface LockEntry {
    file_name: string;
    sha256: string;
}

export function sha256(data: Uint8Array): string {
    return createHash("sha256").update(data).digest("hex");
}

/** File name of the simulator's package: the content decides it (cacheable forever). */
export function packageName(data: Uint8Array): string {
    return `voltems-${sha256(data).slice(0, 12)}.zip`;
}

/** Directory of one Pyodide version (served as /pyodide/<version>/). */
export function versionDir(version: string): string {
    return join(PYODIDE, version);
}

/** Entries of site/public/pyodide/ other than the current version's directory. */
export function staleVersions(entries: string[], version: string): string[] {
    return entries.filter((e) => e !== version);
}

/** Earlier builds' packages (and the unhashed name used before), to be removed. */
export function stalePackages(files: string[], current: string): string[] {
    return files.filter((f) => /^voltems(-[0-9a-f]+)?\.zip$/.test(f) && f !== current);
}

export function wheelUrl(version: string, file: string): string {
    return `https://cdn.jsdelivr.net/pyodide/v${version}/full/${file}`;
}

async function wheel(version: string, entry: LockEntry): Promise<void> {
    const target = join(versionDir(version), entry.file_name);
    if (existsSync(target) && sha256(readFileSync(target)) === entry.sha256) return;
    const response = await fetch(wheelUrl(version, entry.file_name));
    if (!response.ok) throw new Error(`${entry.file_name}: HTTP ${response.status}`);
    const data = new Uint8Array(await response.arrayBuffer());
    if (sha256(data) !== entry.sha256) throw new Error(`${entry.file_name}: sha256 mismatch`);
    writeFileSync(target, data);
    console.log(`  ${entry.file_name} (${Math.round(data.length / 1024)} KiB)`);
}

async function main(): Promise<void> {
    const { version } = JSON.parse(readFileSync(join(SOURCE, "package.json"), "utf-8")) as {
        version: string;
    };
    const OUT = versionDir(version);
    mkdirSync(OUT, { recursive: true });
    // Earlier versions and the flat layout used before: a page only ever asks for its own.
    for (const stale of staleVersions(readdirSync(PYODIDE), version)) {
        rmSync(join(PYODIDE, stale), { recursive: true, force: true });
    }
    for (const file of CORE) copyFileSync(join(SOURCE, file), join(OUT, file));
    const lock = JSON.parse(readFileSync(join(SOURCE, "pyodide-lock.json"), "utf-8")) as {
        packages: Record<string, LockEntry>;
    };
    for (const name of PACKAGES) {
        const entry = lock.packages[name];
        if (!entry) throw new Error(`${name} is not in pyodide-lock.json`);
        await wheel(version, entry);
    }
    const packed = join(OUT, "voltems.zip.tmp");
    execFileSync(process.env.PYTHON ?? "python3", [join(ROOT, "sim", "pack.py"), packed], {
        stdio: "inherit",
    });
    const name = packageName(readFileSync(packed));
    renameSync(packed, join(OUT, name));
    for (const stale of stalePackages(readdirSync(OUT), name)) rmSync(join(OUT, stale));
    const big = [
        "pyodide.asm.wasm",
        "python_stdlib.zip",
        ...PACKAGES.map((n) => lock.packages[n]?.file_name ?? ""),
    ];
    const files = Object.fromEntries(big.map((f) => [f, statSync(join(OUT, f)).size]));
    const manifest = { version, package: name, files };
    writeFileSync(join(OUT, "manifest.json"), `${JSON.stringify(manifest, null, 1)}\n`);
    console.log(`Pyodide ${version} ready in site/public/pyodide/${version}/`);
}

if (process.argv[1] === fileURLToPath(import.meta.url)) await main();
