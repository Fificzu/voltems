import type { DeployEnv } from "./env.ts";

interface WsMessage {
    id?: number;
    type: string;
    success?: boolean;
    result?: unknown;
    error?: { code: string; message: string };
}

export interface SystemLogEntry {
    name: string;
    message: string[];
    level: string;
    source: [string, number];
    timestamp: number;
    count: number;
}

/** Run a single websocket command against HA (auth -> command -> close). */
export async function wsCommand<T>(env: DeployEnv, type: string, timeoutMs = 15_000): Promise<T> {
    const url = `${env.haUrl.replace(/^http/, "ws")}/api/websocket`;
    const ws = new WebSocket(url);

    return new Promise<T>((resolve, reject) => {
        const timer = setTimeout(() => {
            ws.close();
            reject(new Error(`websocket ${type}: timeout`));
        }, timeoutMs);
        const finish = (fn: () => void): void => {
            clearTimeout(timer);
            ws.close();
            fn();
        };

        ws.addEventListener("error", () =>
            finish(() => reject(new Error(`websocket ${type}: error`))),
        );
        ws.addEventListener("message", (event) => {
            const msg = JSON.parse(String(event.data)) as WsMessage;
            if (msg.type === "auth_required") {
                ws.send(JSON.stringify({ type: "auth", access_token: env.haToken }));
            } else if (msg.type === "auth_invalid") {
                finish(() => reject(new Error("websocket: auth_invalid")));
            } else if (msg.type === "auth_ok") {
                ws.send(JSON.stringify({ id: 1, type }));
            } else if (msg.id === 1 && msg.type === "result") {
                if (msg.success) finish(() => resolve(msg.result as T));
                else finish(() => reject(new Error(`${type}: ${msg.error?.message ?? "failed"}`)));
            }
        });
    });
}

/** Warnings/errors collected by HA's system_log that come from the voltems integration. */
export async function voltemsLogEntries(env: DeployEnv): Promise<SystemLogEntry[]> {
    const entries = await wsCommand<SystemLogEntry[]>(env, "system_log/list");
    return entries.filter(
        (entry) => entry.name.includes("voltems") || entry.source[0].includes("voltems"),
    );
}

export async function panelRegistered(env: DeployEnv, urlPath: string): Promise<boolean> {
    const panels = await wsCommand<Record<string, unknown>>(env, "get_panels");
    return urlPath in panels;
}
