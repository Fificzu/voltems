/**
 * Build-time HTML expansion for the site pages (no templating engine):
 * `<!-- @include name -->` inserts site/partials/name.html, `<!-- @icon mdiName -->` an inline
 * Material Design icon from @mdi/js, `%VOLTEMS_VERSION%` the integration's version.
 */
import { readFileSync } from "node:fs";
import * as mdi from "@mdi/js";

const PARTIALS = new URL("../partials/", import.meta.url);
const icons = mdi as Record<string, string>;

export function icon(name: string): string {
    const path = icons[name];
    if (!path) throw new Error(`unknown icon: ${name}`);
    return `<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path fill="currentColor" d="${path}" /></svg>`;
}

export function expandHtml(
    html: string,
    {
        version,
        readPartial = (name: string) => readFileSync(new URL(`${name}.html`, PARTIALS), "utf-8"),
    }: {
        version: string;
        readPartial?: (name: string) => string;
    },
): string {
    const included = html.replace(/<!-- @include ([a-z-]+) -->/g, (_, name: string) =>
        readPartial(name).trim(),
    );
    return included
        .replace(/<!-- @icon (mdi[A-Za-z]+) -->/g, (_, name: string) => icon(name))
        .replaceAll("%VOLTEMS_VERSION%", version);
}
