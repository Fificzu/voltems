import { createInterface } from "node:readline";

/**
 * Ask a yes/no question. `--yes` on the command line answers yes.
 * Works in a TTY and in IDE run consoles (piped stdin). Closed or empty stdin, or CI,
 * means no (fail-closed).
 */
export function confirm(question: string): Promise<boolean> {
    if (process.argv.includes("--yes")) return Promise.resolve(true);
    if (process.env.CI) return Promise.resolve(false);

    return new Promise((resolve) => {
        const rl = createInterface({ input: process.stdin, output: process.stdout });
        let answered = false;
        rl.on("close", () => {
            if (!answered) {
                process.stdout.write("\n");
                resolve(false);
            }
        });
        rl.question(`? ${question} [y/N] `, (answer) => {
            answered = true;
            rl.close();
            resolve(/^(y|yes|t|tak)$/i.test(answer.trim()));
        });
    });
}
