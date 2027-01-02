import {spawn} from "node:child_process";
import {once} from "node:events";

// Chrome's DevTools pipe carries NUL-delimited JSON on descriptors 3 and 4.
async function* messages(output) {
  let text = "";
  for await (const chunk of output.setEncoding("utf8")) {
    text += chunk;
    const parts = text.split("\0");
    text = parts.pop();
    for (const part of parts) yield JSON.parse(part);
  }
}

const [chrome, profile, size, page] = process.argv.slice(2);
const browser = spawn(chrome, [
  "--headless", "--disable-gpu", "--disable-extensions", "--no-first-run", "--no-default-browser-check",
  "--disable-background-networking", "--remote-debugging-pipe", "--user-data-dir=" + profile,
  // Act as a computer with a mouse, also where the machine has none.
  "--blink-settings=primaryHoverType=2,availableHoverTypes=2,primaryPointerType=4,availablePointerTypes=4",
  "--window-size=" + size, "about:blank",
], {stdio:["ignore", "ignore", "inherit", "pipe", "pipe"], windowsHide:true});
const [, , , input, output] = browser.stdio;
// A failed start or a closing browser can break the pipe while a command is in flight.
input.on("error", () => {});
const exited = once(browser, "exit").catch(error => { console.error(error.message); });
const replies = messages(output);
let id = 0, body, pointer, enter, timedOut = false;

async function receive(match) {
  for (;;) {
    const {value: message, done} = await replies.next();
    if (done) throw Error(timedOut ? "Chrome did not finish the dashboard check" : "Chrome closed the DevTools pipe");
    if (message.method === "Runtime.bindingCalled" && message.params.name === "reportDashboardResult") {
      body = message.params.payload;
    }
    if (message.method === "Runtime.bindingCalled" && message.params.name === "pressDashboardRow") {
      pointer = JSON.parse(message.params.payload);
    }
    if (message.method === "Runtime.bindingCalled" && message.params.name === "pressDashboardEnter") enter = true;
    if (message.method === "Runtime.exceptionThrown") {
      const {exception, text} = message.params.exceptionDetails;
      throw Error("The page failed: " + (exception?.description ?? text));
    }
    if (match(message)) return message;
  }
}

async function send(method, params = {}, sessionId) {
  const request = ++id;
  input.write(JSON.stringify({id:request, method, params, sessionId}) + "\0");
  const reply = await receive(message => message.id === request);
  if (reply.error) throw Error(method + ": " + reply.error.message);
  return reply.result;
}

// Keep startup and cleanup within the Python caller's 120-second limit.
let deadline = setTimeout(() => { timedOut = true; browser.kill(); }, 115_000);
try {
  const {targetInfos} = await send("Target.getTargets");
  const {targetId} = targetInfos.find(target => target.type === "page");
  const {sessionId} = await send("Target.attachToTarget", {targetId, flatten:true});
  await send("Page.enable", {}, sessionId);
  await send("Runtime.enable", {}, sessionId);
  await send("Runtime.addBinding", {name:"reportDashboardResult"}, sessionId);
  await send("Runtime.addBinding", {name:"pressDashboardRow"}, sessionId);
  await send("Runtime.addBinding", {name:"pressDashboardEnter"}, sessionId);
  // Observe the fixture result before navigation so even a synchronous failure is reported.
  await send("Page.addScriptToEvaluateOnNewDocument", {source:`
    (() => {
      const observer = new MutationObserver(() => {
        if (!document.body?.hasAttribute("data-result")) return;
        observer.disconnect();
        reportDashboardResult(document.body.cloneNode(false).outerHTML);
      });
      observer.observe(document, {subtree:true, childList:true, attributes:true, attributeFilter:["data-result"]});
    })();
  `}, sessionId);
  const {errorText} = await send("Page.navigate", {url:page}, sessionId);
  if (errorText) throw Error(errorText);
  while (body === undefined) {
    if (!pointer && !enter) await receive(() => body !== undefined || pointer || enter);
    if (pointer) {
      const point = pointer;
      pointer = undefined;
      await send("Input.dispatchMouseEvent", {...point, type:"mouseMoved"}, sessionId);
      await send("Input.dispatchMouseEvent", {...point, type:"mousePressed", button:"left", buttons:1, clickCount:1}, sessionId);
    }
    if (enter) {
      enter = false;
      const key = {key:"Enter", code:"Enter", windowsVirtualKeyCode:13};
      for (let press = 0; press < 2; press++) {
        await send("Input.dispatchKeyEvent", {...key, type:"keyDown", text:"\r"}, sessionId);
        await send("Input.dispatchKeyEvent", {...key, type:"keyUp"}, sessionId);
      }
      await send("Runtime.evaluate", {expression:"window.finishDashboardEnter()"}, sessionId);
    }
  }
  console.log(body);
} finally {
  clearTimeout(deadline);
  if (browser.exitCode === null && browser.signalCode === null) {
    // Closing over DevTools lets Chrome release the temporary profile before pytest cleans up.
    input.write(JSON.stringify({id:++id, method:"Browser.close"}) + "\0");
    deadline = setTimeout(() => browser.kill(), 2000);
  }
  await exited;
  clearTimeout(deadline);
}
