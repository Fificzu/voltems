import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import { posix } from "node:path";
import SftpClient from "ssh2-sftp-client";
import type { DeployEnv } from "./env.ts";

/** OpenSSH-style fingerprint of a raw host key blob: `SHA256:<base64 without padding>`. */
export function fingerprint(key: Buffer): string {
    return `SHA256:${createHash("sha256").update(key).digest("base64").replace(/=+$/, "")}`;
}

/**
 * SFTP session scoped to the integration directory on HA.
 * The server host key is pinned (fail-closed): ssh2 does not verify it by default.
 */
export class Remote {
    private readonly sftp = new SftpClient("voltems-deploy");
    private readonly env: DeployEnv;

    constructor(env: DeployEnv) {
        this.env = env;
    }

    async connect(): Promise<void> {
        const { sshHost, sshPort, sshUser, sshKeyPath, sshHostKey } = this.env;
        let seen = "";
        try {
            await this.sftp.connect({
                host: sshHost,
                port: sshPort,
                username: sshUser,
                privateKey: await readFile(sshKeyPath),
                readyTimeout: 10_000,
                algorithms: { serverHostKey: ["ssh-ed25519"] },
                hostVerifier: (key: Buffer) => {
                    seen = fingerprint(key);
                    return seen === sshHostKey;
                },
            });
        } catch (err) {
            if (seen && seen !== sshHostKey) {
                throw new Error(
                    `SSH host key mismatch for ${sshHost}: expected ${sshHostKey}, got ${seen}. Aborting.`,
                );
            }
            throw err;
        }
    }

    async end(): Promise<void> {
        await this.sftp.end();
    }

    path(rel: string): string {
        const abs = posix.normalize(posix.join(this.env.remoteDir, rel));
        if (!abs.startsWith(`${this.env.remoteDir}/`) && abs !== this.env.remoteDir) {
            throw new Error(`Path escapes integration dir: ${rel}`);
        }
        return abs;
    }

    async exists(rel: string): Promise<boolean> {
        return (await this.sftp.exists(this.path(rel))) !== false;
    }

    async readText(rel: string): Promise<string | undefined> {
        if (!(await this.exists(rel))) return undefined;
        const data = await this.sftp.get(this.path(rel));
        return Buffer.isBuffer(data) ? data.toString("utf-8") : undefined;
    }

    /** Upload via temp file + POSIX rename, so HA never serves a half-written file. */
    async put(rel: string, content: Buffer | string): Promise<void> {
        const target = this.path(rel);
        await this.sftp.mkdir(posix.dirname(target), true);
        const tmp = `${target}.uploading`;
        await this.sftp.put(Buffer.isBuffer(content) ? content : Buffer.from(content), tmp);
        await this.sftp.posixRename(tmp, target);
    }

    async remove(rel: string): Promise<void> {
        if (await this.exists(rel)) {
            await this.sftp.delete(this.path(rel));
        }
    }
}
