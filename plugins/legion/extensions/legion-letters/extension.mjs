import { closeSync, openSync, readFileSync, unlinkSync, watch } from "node:fs";
import { isAbsolute, join } from "node:path";

async function listen() {
    const { COPILOT_HOME, LEGION_LAUNCH_ID, LEGION_OVERSEER_WINDOW, LEGION_ROLE, LEGION_TASK, LEGION_PAIRING } = process.env;
    if (!COPILOT_HOME || !isAbsolute(COPILOT_HOME) || !/^[0-9a-f]{32}$/.test(LEGION_LAUNCH_ID ?? "")
        || LEGION_OVERSEER_WINDOW !== LEGION_LAUNCH_ID || LEGION_ROLE?.toLowerCase() === "member"
        || LEGION_TASK || LEGION_PAIRING) return;

    const { joinSession } = await import("@microsoft/copilot-sdk/extension");
    const session = await joinSession({});
    const path = join(COPILOT_HOME, ".legion-wake-" + LEGION_LAUNCH_ID);
    closeSync(openSync(path, "w", 0o600));
    process.once("exit", () => {
        try { unlinkSync(path); } catch {}
    });
    for (const signal of ["SIGINT", "SIGTERM"]) {
        process.once(signal, () => process.exit(0));
    }

    let last;
    const watcher = watch(path, { persistent: false }, () => {
        try {
            const { thread, message, signal } = JSON.parse(readFileSync(path, "utf8"));
            if (signal && signal !== last && thread === session.sessionId && message) {
                last = signal;
                session.send({ prompt: message, mode: "immediate" }).catch(() => {});
            }
        } catch {} // An overlapping write can leave a partial signal. The message is already saved.
    });
    watcher.on("error", () => watcher.close());
}

await listen().catch(() => {});
