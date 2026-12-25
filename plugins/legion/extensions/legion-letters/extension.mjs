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
    const session = await joinSession({ tools: { definitions: [] }, hooks: { handlers: {} } });
    let release;
    session.on("session.idle", () => release?.());

    while (true) {
        const prompt = await waitForLetter(session.sessionId);
        if (!prompt) return;

        // A fast turn can become idle before send returns.
        const idle = new Promise((resolve) => { release = resolve; });
        await session.send({ prompt });
        await idle;
        release = undefined;
    }
}

await listen().catch(() => {});
process.exit(0);
