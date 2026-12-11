import { existsSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { defineConfig, type HtmlTagDescriptor, type Plugin } from "vite";
import { expandHtml } from "./scripts/html.ts";
import { siteTokensCss } from "./scripts/tokens.ts";

const root = fileURLToPath(new URL(".", import.meta.url));
const repo = fileURLToPath(new URL("..", import.meta.url));
const manifest = JSON.parse(
    readFileSync(new URL("../custom_components/voltems/manifest.json", import.meta.url), "utf-8"),
) as { version: string };

/**
 * The simulator's Python as `npm run site:assets` prepared it: /pyodide/<Pyodide version>/ with
 * the package named by its hash and the sizes of the big files (progress bar, prefetch).
 */
function python(): { base: string; package: string; files: Record<string, number> } {
    const { version } = JSON.parse(
        readFileSync(new URL("../node_modules/pyodide/package.json", import.meta.url), "utf-8"),
    ) as { version: string };
    const file = new URL(`./public/pyodide/${version}/manifest.json`, import.meta.url);
    if (!existsSync(file))
        throw new Error("Run `npm run site:assets` first (no Pyodide manifest).");
    const read = JSON.parse(readFileSync(file, "utf-8")) as {
        package?: string;
        files?: Record<string, number>;
    };
    if (!read.package || !read.files) {
        throw new Error("The Pyodide manifest is incomplete: run `npm run site:assets`.");
    }
    return { base: `/pyodide/${version}/`, package: read.package, files: read.files };
}
const pyodide = python();

/**
 * Panel tokens inlined in every page (no flash of unstyled colours) and the Cloudflare Web
 * Analytics beacon, only when CF_BEACON_TOKEN is set at build time (cookieless, D-148).
 */
function sitePlugin(): Plugin {
    return {
        name: "voltems-site",
        transformIndexHtml: {
            order: "pre",
            handler(html) {
                const token = process.env.CF_BEACON_TOKEN?.trim();
                const tags: HtmlTagDescriptor[] = [
                    {
                        tag: "style",
                        attrs: { id: "vem-tokens" },
                        children: siteTokensCss(),
                        injectTo: "head",
                    },
                ];
                if (token && /^[a-f0-9]{32}$/.test(token)) {
                    tags.push({
                        tag: "script",
                        attrs: {
                            defer: "",
                            src: "https://static.cloudflareinsights.com/beacon.min.js",
                            "data-cf-beacon": JSON.stringify({ token }),
                        },
                        injectTo: "body",
                    });
                }
                return { html: expandHtml(html, { version: manifest.version }), tags };
            },
        },
    };
}

export default defineConfig({
    root,
    publicDir: "public",
    appType: "mpa",
    plugins: [sitePlugin()],
    // The simulator mounts the real panel, which checks its bundle version (D-148).
    define: {
        __VOLTEMS_VERSION__: JSON.stringify(manifest.version),
        __PYODIDE_BASE__: JSON.stringify(pyodide.base),
        __PYODIDE_FILES__: JSON.stringify(pyodide.files),
        __VOLTEMS_PACKAGE__: JSON.stringify(pyodide.package),
    },
    server: { fs: { allow: [repo] } },
    build: {
        outDir: fileURLToPath(new URL("../dist/site", import.meta.url)),
        emptyOutDir: true,
        target: "es2022",
        rollupOptions: {
            input: {
                index: `${root}index.html`,
                instalacja: `${root}instalacja/index.html`,
                symulator: `${root}symulator/index.html`,
                "symulator-panel": `${root}symulator/panel.html`,
                404: `${root}404.html`,
            },
        },
    },
});
