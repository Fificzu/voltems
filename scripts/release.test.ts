import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { bumpManifest, isNewer, prepareChangelog, releaseNotes } from "./release.ts";

const LOG = `# Zmiany

## [Nieopublikowane]

### Naprawiono

- Coś.

## [0.9.0] - 2026-11-10

### Dodano

- Panel.
`;

describe("release helpers (D-109)", () => {
    it("compares versions numerically", () => {
        expect(isNewer("0.9.1", "0.9.0")).toBe(true);
        expect(isNewer("0.10.0", "0.9.9")).toBe(true);
        expect(isNewer("1.0.0", "0.99.0")).toBe(true);
        expect(isNewer("0.9.0", "0.9.0")).toBe(false);
        expect(isNewer("0.8.9", "0.9.0")).toBe(false);
        expect(() => isNewer("v1.0", "0.9.0")).toThrow();
    });

    it("moves the unreleased entries under a dated heading", () => {
        const out = prepareChangelog(LOG, "0.9.1", "2026-11-20");
        expect(out).toContain(
            "## [Nieopublikowane]\n\n## [0.9.1] - 2026-11-20\n\n### Naprawiono\n\n- Coś.\n\n## [0.9.0]",
        );
        expect(releaseNotes(out, "0.9.1")).toBe("### Naprawiono\n\n- Coś.");
        expect(() => prepareChangelog(out, "0.9.2", "2026-11-21")).toThrow(/Nothing under/);
        expect(() => prepareChangelog(LOG, "0.9.0", "2026-11-21")).toThrow(/already/);
    });

    it("extracts the notes of a version, refuses a missing one", () => {
        expect(releaseNotes(LOG, "0.9.0")).toBe("### Dodano\n\n- Panel.");
        expect(() => releaseNotes(LOG, "0.8.0")).toThrow(/no section/);
    });

    it("bumps only to a newer version, keeping 4-space JSON", () => {
        const manifest = `{\n    "domain": "voltems",\n    "version": "0.9.0"\n}\n`;
        expect(bumpManifest(manifest, "0.9.1")).toBe(
            `{\n    "domain": "voltems",\n    "version": "0.9.1"\n}\n`,
        );
        expect(() => bumpManifest(manifest, "0.9.0")).toThrow(/not newer/);
    });

    it("the version in manifest.json has its section in CHANGELOG.md", () => {
        const root = new URL("../", import.meta.url);
        const { version } = JSON.parse(
            readFileSync(new URL("custom_components/voltems/manifest.json", root), "utf-8"),
        ) as { version: string };
        const changelog = readFileSync(new URL("CHANGELOG.md", root), "utf-8");
        expect(releaseNotes(changelog, version).length).toBeGreaterThan(0);
    });
});
