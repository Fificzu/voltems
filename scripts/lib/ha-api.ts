import { setTimeout as sleep } from "node:timers/promises";
import type { DeployEnv } from "./env.ts";

const DOMAIN = "voltems";

export interface CheckConfigResult {
    result: "valid" | "invalid";
    errors: string | null;
    warnings: string | null;
}

export interface ConfigEntry {
    entry_id: string;
    domain: string;
    title: string;
    state: string;
    reason: string | null;
}

/** Thin REST client for the HA endpoints used by deploy/dev scripts. */
export class HaApi {
    private readonly env: DeployEnv;

    constructor(env: DeployEnv) {
        this.env = env;
    }

    private async request<T>(method: "GET" | "POST", path: string, body?: unknown): Promise<T> {
        const init: RequestInit = {
            method,
            headers: {
                Authorization: `Bearer ${this.env.haToken}`,
                "Content-Type": "application/json",
            },
            signal: AbortSignal.timeout(30_000),
        };
        if (body !== undefined) init.body = JSON.stringify(body);
        const res = await fetch(`${this.env.haUrl}${path}`, init);
        if (!res.ok) {
            throw new Error(`${method} ${path} -> HTTP ${res.status}: ${await res.text()}`);
        }
        const type = res.headers.get("content-type") ?? "";
        return (type.includes("application/json") ? res.json() : res.text()) as Promise<T>;
    }

    async isUp(): Promise<boolean> {
        try {
            const res = await fetch(`${this.env.haUrl}/api/config`, {
                headers: { Authorization: `Bearer ${this.env.haToken}` },
                signal: AbortSignal.timeout(5_000),
            });
            if (!res.ok) return false;
            const config = (await res.json()) as { state?: string };
            return config.state === "RUNNING";
        } catch {
            return false;
        }
    }

    version(): Promise<{ version: string }> {
        return this.request("GET", "/api/config");
    }

    checkConfig(): Promise<CheckConfigResult> {
        return this.request("POST", "/api/config/core/check_config");
    }

    async restart(): Promise<void> {
        try {
            await this.request("POST", "/api/services/homeassistant/restart");
        } catch {
            // HA may drop the connection while shutting down; waitForRestart() is the judge.
        }
    }

    /** Wait until HA goes down and comes back RUNNING. */
    async waitForRestart(downTimeoutMs = 60_000, upTimeoutMs = 240_000): Promise<void> {
        const downBy = Date.now() + downTimeoutMs;
        while (Date.now() < downBy && (await this.isUp())) {
            await sleep(1_000);
        }
        const upBy = Date.now() + upTimeoutMs;
        while (Date.now() < upBy) {
            if (await this.isUp()) return;
            await sleep(2_000);
        }
        throw new Error(`HA did not come back within ${upTimeoutMs / 1000}s.`);
    }

    async entries(): Promise<ConfigEntry[]> {
        return this.request("GET", `/api/config/config_entries/entry?domain=${DOMAIN}`);
    }

    async reloadEntry(entryId: string): Promise<void> {
        await this.request("POST", `/api/config/config_entries/entry/${entryId}/reload`);
    }
}
