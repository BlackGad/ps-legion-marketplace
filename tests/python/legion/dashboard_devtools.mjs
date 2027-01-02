// Headless Chrome over its DevTools port, for the scripts that take pictures of the dashboard.
import {spawn} from "node:child_process";
import {once} from "node:events";
import {readFile} from "node:fs/promises";
import {join} from "node:path";
import {setTimeout as delay} from "node:timers/promises";

export async function until(check, message, timeout = 3000) {
  for (const deadline = Date.now() + timeout; Date.now() < deadline;) {
    const result = await check();
    if (result) return result;
    await delay(30);
  }
  throw Error(message);
}

function connect(url) {
  const server = new WebSocket(url), pending = new Map();
  let id = 0;
  server.addEventListener("message", ({data}) => {
    const reply = JSON.parse(data);
    const listener = pending.get(reply.id);
    if (!listener) return;
    pending.delete(reply.id);
    if (reply.error) listener.reject(Error(reply.error.message));
    else listener.resolve(reply.result);
  });
  server.addEventListener("close", () => {
    for (const listener of pending.values()) listener.reject(Error("Chrome closed the DevTools connection"));
    pending.clear();
  });
  return {
    server,
    async send(method, params = {}) {
      const next = ++id;
      const result = new Promise((resolve, reject) => {
        const timer = setTimeout(() => {
          pending.delete(next);
          reject(Error(method + " timed out"));
        }, 15000);
        pending.set(next, {
          resolve: value => { clearTimeout(timer); resolve(value); },
          reject: error => { clearTimeout(timer); reject(error); },
        });
      });
      server.send(JSON.stringify({id:next, method, params}));
      return result;
    },
  };
}

export async function openChrome(chrome, profile, ...flags) {
  const browser = spawn(chrome, [
    "--headless", "--disable-gpu", "--disable-extensions", "--no-first-run", "--no-default-browser-check",
    "--disable-background-networking", "--remote-debugging-port=0", "--user-data-dir=" + profile, ...flags, "about:blank",
  ], {stdio:"ignore", windowsHide:true});
  let socket, send;
  async function close() {
    if (send) await send("Browser.close").catch(() => {});
    socket?.close();
    if (browser.exitCode === null) {
      const exited = once(browser, "exit");
      browser.kill();
      await exited;
    }
  }
  try {
    const activePort = await until(() => readFile(join(profile, "DevToolsActivePort"), "utf8").catch(() => null), "Chrome did not start", 120000);
    const [port] = activePort.split("\n");
    const tabs = await (await fetch("http://127.0.0.1:" + port + "/json/list")).json();
    ({server:socket, send} = connect(tabs.find(tab => tab.type === "page").webSocketDebuggerUrl));
    await once(socket, "open");
  } catch (error) {
    await close();
    throw error;
  }
  return {send, close};
}
