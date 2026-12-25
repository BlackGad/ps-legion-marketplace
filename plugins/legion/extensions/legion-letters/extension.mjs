import { execFile } from "node:child_process";

function waitForLetter(sessionId) {
    return new Promise((resolve) => {
        const waiter = execFile("legion", ["_wait-letters"], { windowsHide: true }, (error, _stdout, stderr) => {
            // Exit 2 with the single stderr line is the same wake signal used by the Claude hook.
            const notice = stderr.trim();
            resolve(error?.code === 2 && !/[\r\n]/.test(notice) ? notice : "");
        });
        waiter.stdin.on("error", () => {});
        waiter.stdin.end(JSON.stringify({ sessionId }));
    });
}

async function listen() {
    const { LEGION_LAUNCH_ID, LEGION_ROLE, LEGION_TASK } = process.env;
    if (!LEGION_LAUNCH_ID || LEGION_ROLE?.toLowerCase() === "member" || LEGION_TASK) return;

    const { joinSession } = await import("@microsoft/copilot-sdk/extension");
    const session = await joinSession({});
    let release;
    // session.idle waits for background shells and agents too, so letters would wait with it.
    session.on("assistant.idle", () => release?.());
    const nextIdle = () => new Promise((resolve) => { release = resolve; });

    while (true) {
        // The first wait can end at once, because Copilot reports its session only with the first turn.
        let idle = nextIdle();
        const prompt = await waitForLetter(session.sessionId);
        if (prompt) {
            // A fast turn can become idle before send returns.
            idle = nextIdle();
            // A busy session reads it after its present step, not after the whole turn.
            await session.send({ prompt, mode: "immediate" }).catch(() => {}); // The letter stays in Inbox.
        }
        await idle;
    }
}

await listen().catch(() => {});
process.exit(0);
