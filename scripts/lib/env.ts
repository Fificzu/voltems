import { homedir } from "node:os";
import { posix } from "node:path";

export interface DeployEnv {
    haUrl: string;
    haToken: string;
    sshHost: string;
    sshPort: number;
    sshUser: string;
    sshKeyPath: string;
    /** Pinned server host key, `SHA256:<base64>` as printed by `ssh-keygen -l`. */
    sshHostKey: string;
    remoteDir: string;
}

const REMOTE_SUFFIX = "/custom_components/voltems";

function required(name: string): string {
    const value = process.env[name]?.trim();
    if (!value) {
        throw new Error(`Missing ${name} in .env.local (see .env.example).`);
    }
    return value;
}

function expandHome(path: string): string {
    return path.startsWith("~/") ? `${homedir()}${path.slice(1)}` : path;
}

/** Load and validate deploy settings. Fails closed on anything missing or suspicious. */
export function loadEnv(): DeployEnv {
    const configDir = required("HA_CONFIG_DIR").replace(/\/+$/, "");
    if (!posix.isAbsolute(configDir) || configDir === "") {
        throw new Error(`HA_CONFIG_DIR must be an absolute path, got "${configDir}".`);
    }
    const remoteDir = posix.normalize(`${configDir}${REMOTE_SUFFIX}`);
    // Never let a misconfiguration point uploads/deletes at anything else on the HA box.
    if (!remoteDir.endsWith(REMOTE_SUFFIX) || remoteDir.includes("..")) {
        throw new Error(`Refusing remote dir "${remoteDir}".`);
    }

    const hostKey = required("HA_SSH_HOST_KEY");
    if (!/^SHA256:[A-Za-z0-9+/]{43}$/.test(hostKey)) {
        throw new Error(
            'HA_SSH_HOST_KEY must look like "SHA256:..." (ssh-keygen -F <host> -l, ED25519 line).',
        );
    }

    return {
        haUrl: required("HA_URL").replace(/\/+$/, ""),
        haToken: required("HA_TOKEN"),
        sshHost: required("HA_SSH_HOST"),
        sshPort: Number.parseInt(process.env.HA_SSH_PORT ?? "22", 10),
        sshUser: required("HA_SSH_USER"),
        sshKeyPath: expandHome(required("HA_SSH_KEY")),
        sshHostKey: hostKey,
        remoteDir,
    };
}
