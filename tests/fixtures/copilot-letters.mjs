import assert from "node:assert/strict";
import fs from "node:fs";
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
    signal("first", "Read Inbox.", "one");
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
