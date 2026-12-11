import { styleText } from "node:util";

export const log = {
    step: (msg: string): void => console.log(styleText("cyan", `▶ ${msg}`)),
    info: (msg: string): void => console.log(`  ${msg}`),
    ok: (msg: string): void => console.log(styleText("green", `✓ ${msg}`)),
    warn: (msg: string): void => console.warn(styleText("yellow", `! ${msg}`)),
    error: (msg: string): void => console.error(styleText("red", `✗ ${msg}`)),
};
