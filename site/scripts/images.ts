/**
 * npm run site:images
 *
 * WebP copies of the README screenshots for the site (assets/screenshots → site/public/img).
 * Run after `npm run screenshots`. Needs `cwebp` (brew install webp); the output is committed,
 * so the Docker build needs no image tooling.
 */
import { execFileSync } from "node:child_process";
import { mkdirSync, readdirSync } from "node:fs";
import { basename, join } from "node:path";
import { fileURLToPath } from "node:url";

const SRC = fileURLToPath(new URL("../../assets/screenshots/", import.meta.url));
const OUT = fileURLToPath(new URL("../public/img/", import.meta.url));

/** [source dir, output dir, max width] */
const JOBS: ReadonlyArray<readonly [string, string, number]> = [
    ["mobile", "mobile", 760],
    ["desktop", "desktop", 1600],
];

function webp(src: string, dst: string, width: number): void {
    execFileSync("cwebp", [
        "-quiet",
        "-q",
        "82",
        "-m",
        "6",
        "-resize",
        String(width),
        "0",
        src,
        "-o",
        dst,
    ]);
    console.log(`  ${dst.replace(OUT, "img/")}`);
}

for (const [from, to, width] of JOBS) {
    mkdirSync(join(OUT, to), { recursive: true });
    for (const file of readdirSync(join(SRC, from)).filter((f) => f.endsWith(".png"))) {
        webp(join(SRC, from, file), join(OUT, to, `${basename(file, ".png")}.webp`), width);
    }
}
