import { describe, expect, it } from "vitest";
import { packageName, stalePackages, staleVersions, versionDir } from "./pyodide";

describe("the simulator's Python package", () => {
    it("is named by its content", () => {
        const a = packageName(new TextEncoder().encode("a"));
        expect(a).toMatch(/^voltems-[0-9a-f]{12}\.zip$/);
        expect(packageName(new TextEncoder().encode("a"))).toBe(a);
        expect(packageName(new TextEncoder().encode("b"))).not.toBe(a);
    });

    it("replaces earlier builds' packages and nothing else", () => {
        const files = [
            "voltems.zip",
            "voltems-0123456789ab.zip",
            "voltems-3ced29e5eae4.zip",
            "python_stdlib.zip",
            "manifest.json",
        ];
        expect(stalePackages(files, "voltems-3ced29e5eae4.zip")).toEqual([
            "voltems.zip",
            "voltems-0123456789ab.zip",
        ]);
    });

    it("lives in its Pyodide version's directory; earlier ones and the flat layout go", () => {
        expect(versionDir("314.0.8")).toMatch(/site\/public\/pyodide\/314\.0\.8$/);
        const entries = ["314.0.7", "314.0.8", "manifest.json", "voltems.zip", "pyodide.mjs"];
        expect(staleVersions(entries, "314.0.8")).toEqual([
            "314.0.7",
            "manifest.json",
            "voltems.zip",
            "pyodide.mjs",
        ]);
    });
});
