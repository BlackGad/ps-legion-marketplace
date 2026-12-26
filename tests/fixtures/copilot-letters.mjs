import assert from "node:assert/strict";
import fs from "node:fs";
import { spawnSync } from "node:child_process";
import { syncBuiltinESMExports } from "node:module";
import { join } from "node:path";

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
    const deadline = setTimeout(() => { throw new Error("The watched file was not delivered"); }, 4000);
    const first = new Promise((resolve) => { receive = resolve; });
    const result = spawnSync(process.argv[3], ["-I", "-X", "utf8", process.argv[4]], {
        input: JSON.stringify({ call: "wake", profile: process.env.COPILOT_HOME, launch: process.env.LEGION_LAUNCH_ID, thread: "first", message: "Read Inbox." }),
        encoding: "utf8",
        timeout: 5000,
    });
    assert.equal(result.status, 0, result.stderr);
    assert.deepEqual(JSON.parse(result.stdout), { woken: true });
    await first;
    clearTimeout(deadline);

    onChange();
    signal("other", "Wrong chat.", "two");
    onChange();
    session.sessionId = "after-clear";
    signal("after-clear", "Read the channel.", "three");
    onChange();
    assert.deepEqual(delivered, [
        { prompt: "Read Inbox.", mode: "immediate" },
        { prompt: "Read the channel.", mode: "immediate" },
    ]);
}
