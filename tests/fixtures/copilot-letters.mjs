import assert from "node:assert/strict";
import fs from "node:fs";
import { execFile } from "node:child_process";
import { syncBuiltinESMExports } from "node:module";
import { join } from "node:path";
import { promisify } from "node:util";

const path = join(process.env.COPILOT_HOME, ".legion-wake-" + "a".repeat(32));
const delivered = [];
let receive;
let onChange;
const watch = fs.watch;
fs.watch = (path, options, callback) => {
    onChange = callback;
    return watch(path, options, callback);
};
syncBuiltinESMExports();

let joined = false;
const session = {
    sessionId: "first",
    async send(value) {
        delivered.push(value);
        receive?.();
    },
};
globalThis.joinFixtureSession = async () => {
    joined = true;
    return session;
};
await import("./extension.mjs");
if (process.argv[2] !== "guardian") {
    assert.equal(joined, false);
    assert.equal(fs.existsSync(path), false);
} else {
    assert.ok(joined && fs.existsSync(path));
    const signal = (thread, message, id) => fs.writeFileSync(path, JSON.stringify({ thread, message, signal: id }));
    const first = new Promise((resolve) => { receive = resolve; });
    // A blocking start would keep macOS from activating the watch before the write.
    const wake = promisify(execFile)(process.argv[3], ["-I", "-X", "utf8", process.argv[4]], { timeout: 60000 });
    wake.child.stdin.end(JSON.stringify({ call: "wake", profile: process.env.COPILOT_HOME, launch: process.env.LEGION_LAUNCH_ID, thread: "first", message: "Read Inbox." }));
    assert.deepEqual(JSON.parse((await wake).stdout), { woken: true });
    // The delivery limit starts once the helper has answered, so its start-up does not count.
    const deadline = setTimeout(() => { throw new Error("The watched file was not delivered"); }, 4000);
    await first;
    clearTimeout(deadline);

    onChange();
    signal("other", "Wrong chat.", "two");
    onChange();
    session.sessionId = "after-clear";
    signal("after-clear", "Read Inbox.", "three");
    onChange();
    assert.deepEqual(delivered, [
        { prompt: "Read Inbox.", mode: "immediate" },
        { prompt: "Read Inbox.", mode: "immediate" },
    ]);
}
