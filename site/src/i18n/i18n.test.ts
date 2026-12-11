import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { t } from "./i18n";

const SRC = fileURLToPath(new URL("..", import.meta.url));

function sources(dir: string): string[] {
    return readdirSync(dir, { withFileTypes: true }).flatMap((e) => {
        const path = join(dir, e.name);
        if (e.isDirectory()) return sources(path);
        return e.name.endsWith(".ts") && !e.name.endsWith(".test.ts") ? [path] : [];
    });
}

describe("site translations", () => {
    it("interpolates and shows missing keys", () => {
        expect(t("plan.buy", { value: "0,59" })).toBe("Zakup 0,59 zł/kWh");
        expect(t("no.such.key")).toBe("no.such.key");
    });

    it("has every key the site code uses", () => {
        const used = sources(SRC).flatMap((file) =>
            [...readFileSync(file, "utf-8").matchAll(/\bt\("([a-z_.]+)"/g)].map((m) => m[1] ?? ""),
        );
        expect(used.length).toBeGreaterThan(5);
        for (const key of used) expect(t(key), key).not.toBe(key);
    });
});
