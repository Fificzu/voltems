import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

const root = fileURLToPath(new URL(".", import.meta.url));
const manifestPath = fileURLToPath(
    new URL("../custom_components/voltems/manifest.json", import.meta.url),
);

// manifest.json is the single source of truth for the version.
const { version } = JSON.parse(readFileSync(manifestPath, "utf-8")) as { version: string };

export default defineConfig({
    root,
    define: {
        __VOLTEMS_VERSION__: JSON.stringify(version),
    },
    build: {
        outDir: fileURLToPath(new URL("../custom_components/voltems/frontend", import.meta.url)),
        // Keep .gitkeep and the .dev marker; we only (over)write the bundle.
        emptyOutDir: false,
        target: "es2022",
        sourcemap: true,
        lib: {
            entry: "src/voltems-panel.ts",
            formats: ["es"],
            fileName: () => "voltems-panel.js",
        },
    },
    test: {
        root: fileURLToPath(new URL("..", import.meta.url)),
        include: ["frontend/src/**/*.test.ts", "scripts/**/*.test.ts", "site/**/*.test.ts"],
        environment: "node",
        coverage: {
            provider: "v8",
            include: ["frontend/src/**/*.ts"],
            exclude: [
                "frontend/src/**/*.test.ts",
                "frontend/src/types/**",
                "frontend/src/**/*.d.ts",
            ],
            reporter: ["text-summary", "html"],
            reportsDirectory: "coverage",
        },
    },
});
