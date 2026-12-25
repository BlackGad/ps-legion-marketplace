import assert from "node:assert/strict";
import childProcess from "node:child_process";
import { syncBuiltinESMExports } from "node:module";
import { setImmediate } from "node:timers/promises";

const mode = process.argv[2];
const pointer = "A letter arrived. Read it with inbox and take it before working.";
const prompts = [];
const waits = [];
let joins = 0;
let idle;
let finishSend;

globalThis.joinFixtureSession = async () => {
    joins++;
    return {
        sessionId: "fixture-thread",
        on(event, handler) {
            assert.equal(event, "session.idle");
            idle = handler;
        },
        async send({ prompt }) {
            prompts.push(prompt);
            await new Promise((resolve) => { finishSend = resolve; });
        },
    };
};

childProcess.execFile = (command, args, options, done) => {
    assert.equal(command, "legion");
    assert.deepEqual(args, ["_wait-letters"]);
    assert.equal(options.windowsHide, true);
    return {
        stdin: {
            on() {},
            end(input) {
                assert.deepEqual(JSON.parse(input), { sessionId: "fixture-thread" });
                waits.push(done);
                if (mode === "missing") done({ code: "ENOENT" }, "", "");
            },
        },
    };
};
syncBuiltinESMExports();

if (mode === "guardian") {
    process.on("exit", () => {
        assert.equal(waits.length, 4);
        assert.deepEqual(prompts, [pointer, pointer]);
    });
    // Keep the test alive while the fake session is busy.
    const keepAlive = setTimeout(() => { throw new Error("extension did not finish"); }, 5000);
    const extension = import("./extension.mjs");
    while (!waits.length) await setImmediate();
    waits[0](null, "", ""); // Copilot has not reported the session yet.
    await setImmediate();
    assert.equal(waits.length, 1);
    idle();
    await setImmediate();
    assert.equal(waits.length, 2);
    idle(); // A turn of the person cannot release the turn for a letter.
    waits[1]({ code: 2 }, "", pointer + "\r\n");
    await setImmediate();
    assert.deepEqual(prompts, [pointer]);
    finishSend();
    await setImmediate();
    assert.equal(waits.length, 2);
    idle();
    await setImmediate();
    assert.equal(waits.length, 3);
    waits[2]({ code: 2 }, "", pointer + "\n");
    await setImmediate();
    assert.deepEqual(prompts, [pointer, pointer]);
    idle(); // The idle event can arrive before send returns.
    finishSend();
    await setImmediate();
    assert.equal(waits.length, 4);
    waits[3]({ code: "ENOENT" }, "", "");
    await extension;
    clearTimeout(keepAlive);
} else {
    process.on("exit", () => {
        assert.equal(joins, mode === "missing" ? 1 : 0);
        assert.equal(waits.length, joins);
        assert.deepEqual(prompts, []);
    });
    await import("./extension.mjs");
}
