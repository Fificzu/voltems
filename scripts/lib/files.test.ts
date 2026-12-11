import { mkdir, mkdtemp, readFile, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { buildManifest, DEV_MARKER, diffManifests, needsRestart, touchesBundle } from "./files.ts";
import { fingerprint } from "./remote.ts";

describe("buildManifest", () => {
    it("hashes deployable files and skips caches and markers", async () => {
        const root = await mkdtemp(join(tmpdir(), "voltems-"));
        await mkdir(join(root, "__pycache__"));
        await mkdir(join(root, "frontend"));
        await writeFile(join(root, "__init__.py"), "x");
        await writeFile(join(root, "__pycache__", "a.cpython-314.pyc"), "x");
        await writeFile(join(root, "frontend", ".gitkeep"), "");
        await writeFile(join(root, "frontend", ".dev"), "");
        await writeFile(join(root, "frontend", "voltems-panel.js"), "y");
        await writeFile(join(root, ".DS_Store"), "");

        const manifest = await buildManifest(root);

        expect(Object.keys(manifest)).toEqual(["__init__.py", "frontend/voltems-panel.js"]);
        expect(manifest["__init__.py"]).toMatch(/^[0-9a-f]{64}$/);
    });
});

describe("diffManifests", () => {
    it("reports changed, added and removed files", () => {
        const diff = diffManifests({ a: "1", b: "2", gone: "3" }, { a: "1", b: "X", c: "4" });
        expect(diff).toEqual({ changed: ["b", "c"], removed: ["gone"] });
    });
});

describe("restart / bundle classification", () => {
    it("restarts for python, manifest and translations only", () => {
        expect(needsRestart(["frontend/voltems-panel.js"])).toBe(false);
        expect(needsRestart(["panel.py"])).toBe(true);
        expect(needsRestart(["manifest.json"])).toBe(true);
        expect(needsRestart(["translations/pl.json"])).toBe(true);
        expect(needsRestart(["data/catalog/tariffs.json"])).toBe(true);
    });

    it("detects bundle changes", () => {
        expect(touchesBundle(["frontend/voltems-panel.js"])).toBe(true);
        expect(touchesBundle(["panel.py"])).toBe(false);
    });
});

describe("fingerprint", () => {
    it("matches OpenSSH SHA256 format (no base64 padding)", () => {
        const fp = fingerprint(Buffer.from("key"));
        expect(fp).toMatch(/^SHA256:[A-Za-z0-9+/]{43}$/);
    });
});

describe("contract with the Python side", () => {
    it("DEV_MARKER matches const.FRONTEND_DIR / const.DEV_MARKER", async () => {
        const constPy = await readFile(
            new URL("../../custom_components/voltems/const.py", import.meta.url),
            "utf-8",
        );
        const value = (name: string): string | undefined =>
            new RegExp(`^${name}: Final = "([^"]*)"`, "m").exec(constPy)?.[1];
        expect(DEV_MARKER).toBe(`${value("FRONTEND_DIR")}/${value("DEV_MARKER")}`);
    });
});
