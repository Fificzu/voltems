/**
 * npm run i18n:sync
 *
 * v1 ships Polish only (D-019, D-031). Home Assistant picks integration translations by the
 * user's *profile* language and shows raw keys when the file is missing, so every supported
 * fallback language gets a copy of pl.json. Replace a copy with a real translation when it exists.
 */
import { copyFile, readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";

const DIR = fileURLToPath(new URL("../custom_components/voltems/translations/", import.meta.url));
const SOURCE = "pl.json";
const COPIES = ["en.json"];

export async function syncTranslations(): Promise<string[]> {
    JSON.parse(await readFile(`${DIR}${SOURCE}`, "utf-8")); // fail fast on invalid JSON
    for (const target of COPIES) {
        await copyFile(`${DIR}${SOURCE}`, `${DIR}${target}`);
    }
    return COPIES;
}

if (import.meta.url === `file://${process.argv[1]}`) {
    const copies = await syncTranslations();
    console.log(`Synced ${SOURCE} -> ${copies.join(", ")}`);
}
