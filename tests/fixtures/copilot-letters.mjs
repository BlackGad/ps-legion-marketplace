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
let failSend;

globalThis.joinFixtureSession = async () => {
    joins++;
    return {
        sessionId: "fixture-thread",
        on(event, handler) {
            assert.equal(event, "assistant.idle");
            idle = handler;
        },
        async send({ prompt, mode: delivery }) {
            assert.equal(delivery, "immediate");
            prompts.push(prompt);
            await new Promise((resolve, reject) => { finishSend = resolve; failSend = reject; });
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
        assert.equal(waits.length, 5);
        assert.deepEqual(prompts, [pointer, pointer, pointer]);
    });
    import("./extension.mjs");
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
    waits[3]({ code: 2 }, "", pointer + "\n");
    await setImmediate();
    failSend(new Error("fixture"));
    await setImmediate();
    idle(); // A failed send does not end the waiting.
    await setImmediate();
    process.exit();
} else if (mode === "missing") {
    process.on("exit", () => {
        assert.equal(waits.length, 2);
        assert.deepEqual(prompts, []);
    });
    import("./extension.mjs");
    while (!waits.length) await setImmediate();
    await setImmediate();
    assert.equal(waits.length, 1);
    idle(); // An update can replace the command, so the next turn tries again.
    await setImmediate();
    process.exit();
} else {
    process.on("exit", () => {
        assert.equal(joins, 0);
        assert.equal(waits.length, 0);
        assert.deepEqual(prompts, []);
    });
    await import("./extension.mjs");
}
