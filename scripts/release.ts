/**
 * Release helpers (D-109).
 *
 *   npm run release:prep -- 0.9.1   version in manifest.json + "Nieopublikowane" -> "## [0.9.1] - date"
 *   node scripts/release.ts notes 0.9.1   prints that CHANGELOG section (CI: GitHub release notes)
 *
 * The tag (`git tag v0.9.1 && git push --tags`) stays a manual step: the release workflow checks
 * that it matches manifest.json and publishes voltems.zip with these notes.
 */
import { readFile, writeFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";

const ROOT = new URL("../", import.meta.url);
const MANIFEST = fileURLToPath(new URL("custom_components/voltems/manifest.json", ROOT));
const CHANGELOG = fileURLToPath(new URL("CHANGELOG.md", ROOT));
export const UNRELEASED = "## [Nieopublikowane]";
const SEMVER = /^(\d+)\.(\d+)\.(\d+)$/;

function parts(version: string): [number, number, number] {
    const m = SEMVER.exec(version);
    if (!m) throw new Error(`Not a version (X.Y.Z): ${version}`);
    return [Number(m[1]), Number(m[2]), Number(m[3])];
}

/** True when `next` is a higher X.Y.Z than `current`. */
export function isNewer(next: string, current: string): boolean {
    const a = parts(next);
    const b = parts(current);
    for (let i = 0; i < 3; i++) {
        if (a[i] !== b[i]) return (a[i] ?? 0) > (b[i] ?? 0);
    }
    return false;
}

/** Heading positions of the `## [...]` sections. */
function sections(text: string): { title: string; start: number; body: number }[] {
    const found: { title: string; start: number; body: number }[] = [];
    const re = /^## \[([^\]]+)\][^\n]*\n/gm;
    for (let m = re.exec(text); m; m = re.exec(text)) {
        found.push({ title: m[1] ?? "", start: m.index, body: m.index + m[0].length });
    }
    return found;
}

/** The body of a version's section (without its heading), trimmed. */
export function releaseNotes(changelog: string, version: string): string {
    const all = sections(changelog);
    const index = all.findIndex((s) => s.title === version);
    const section = all[index];
    if (!section) throw new Error(`CHANGELOG has no section for ${version}`);
    const end = all[index + 1]?.start ?? changelog.length;
    const body = changelog.slice(section.body, end).trim();
    if (!body) throw new Error(`CHANGELOG section ${version} is empty`);
    return body;
}

/** Move the "Nieopublikowane" entries under a dated heading for `version`. */
export function prepareChangelog(changelog: string, version: string, date: string): string {
    const all = sections(changelog);
    const index = all.findIndex((s) => s.title === "Nieopublikowane");
    const unreleased = all[index];
    if (!unreleased) throw new Error(`CHANGELOG has no "${UNRELEASED}" section`);
    if (all.some((s) => s.title === version)) throw new Error(`CHANGELOG already has ${version}`);
    const end = all[index + 1]?.start ?? changelog.length;
    const entries = changelog.slice(unreleased.body, end).trim();
    if (!entries) throw new Error("Nothing under Nieopublikowane: describe the changes first");
    return `${changelog.slice(0, unreleased.start)}${UNRELEASED}\n\n## [${version}] - ${date}\n\n${entries}\n\n${changelog.slice(end)}`.replace(
        /\n{3,}/g,
        "\n\n",
    );
}

/** manifest.json with a new version (formatting kept: 4 spaces). */
export function bumpManifest(manifest: string, version: string): string {
    const data = JSON.parse(manifest) as { version: string };
    if (!isNewer(version, data.version)) {
        throw new Error(`${version} is not newer than ${data.version}`);
    }
    data.version = version;
    return `${JSON.stringify(data, null, 4)}\n`;
}

async function main(command: string | undefined, version: string | undefined): Promise<void> {
    if (!version || (command !== "prep" && command !== "notes")) {
        throw new Error("Usage: node scripts/release.ts prep|notes X.Y.Z");
    }
    const changelog = await readFile(CHANGELOG, "utf-8");
    if (command === "notes") {
        process.stdout.write(`${releaseNotes(changelog, version)}\n`);
        return;
    }
    const today = new Date().toISOString().slice(0, 10);
    const manifest = bumpManifest(await readFile(MANIFEST, "utf-8"), version);
    const prepared = prepareChangelog(changelog, version, today);
    await writeFile(MANIFEST, manifest);
    await writeFile(CHANGELOG, prepared);
    console.log(`Version ${version}: manifest.json and CHANGELOG.md updated.`);
    console.log(
        `Next: npm run check, commit, push, wait for CI, then: git tag v${version} && git push --tags`,
    );
}

if (import.meta.url === `file://${process.argv[1]}`) {
    await main(process.argv[2], process.argv[3]);
}
