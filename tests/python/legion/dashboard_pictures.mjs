import {spawn} from "node:child_process";
import {once} from "node:events";
import {mkdtemp, readFile, readdir, rm, writeFile} from "node:fs/promises";
import {createServer} from "node:http";
import {join} from "node:path";
import {setTimeout as delay} from "node:timers/promises";

const [chrome, output, compare] = process.argv.slice(2);
const fixture = JSON.parse(await readFile(join(output, "fixture.json"), "utf8"));
const template = await readFile(join(output, "page.html"), "utf8");
const {project, question, milestone, readings} = fixture;
const guardian = "guardian:stone", shop = "project:" + project;
const button = id => "[data-id=" + JSON.stringify(id) + "]";
const all = readings[""];
const letter = "letter:" + all.data.letters[0].id;
const conversation = all.data.guardians.find(person => person.id === "stone").conversations.find(chat => chat.window && chat.story);
const story = "chat:" + conversation.session + ":" + conversation.id;
const subscription = {
  name: "Desk", heading: "Codex Business", key: "desk",
  accounts: [{name:"desk", kind:"local"}], windows: [{label:"Week", percent:60, text:"60%"}],
};
const image = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jX2sAAAAASUVORK5CYII=";

function installFixture(fixture, state, subscription, image) {
  localStorage.clear();
  sessionStorage.clear();
  if (!state.signIn) {
    sessionStorage.setItem("legion-dashboard-tab", JSON.stringify({key:"sample", by:"project", selection:state.selection}));
  }
  Date.now = () => Date.parse(fixture.readings[""].data.read_at);
  let answered = false, pinned = false;
  window.pictureRefresh = "";
  window.fetch = async (path, options) => {
    const url = new URL(path, location.href), place = url.searchParams.get("place") || "";
    switch (url.pathname) {
      case "/dashboard/view": {
        if (window.pictureRefresh === "stale") return Response.json({code:"unavailable", detail:"Read failed."}, {status:503});
        const answer = structuredClone(
          (pinned && fixture.variants.pinned) || fixture.variants[state.variant] || fixture.readings[place] ||
          fixture.readings[place.split("/").slice(0, 2).join("/")]
        );
        if (state.runRoadmap) {
          const run = answer.data.runs.find(run => run.id === "card-form-1");
          const labels = answer.display.work["run:card-form-1"];
          if (run) run.task_key = fixture.milestone.split("/").at(-1) + "/1";
          if (labels && answer.data.project?.id === fixture.project) {
            labels.taskLabel = "Payment · task 1 of 2";
            labels.taskPlace = "task 1 of 2";
            labels.taskMilestone = fixture.milestone;
          }
        }
        if (state.lateRun) {
          const run = answer.data.runs.find(run => run.id === "card-form-1");
          const labels = answer.display.work["run:card-form-1"];
          run.state = "overdue";
          Object.assign(labels, {late:"!", lateBy:17, elapsed:47, time:"47 min !", color:"low"});
        }
        if (answered) answer.display.answers = {[fixture.question]:{answer:"Done", state:"new"}};
        if (window.pictureRefresh === "history-unreadable") {
          Object.assign(answer.display.history, {failed:place, problem:"This history file could not be read."});
        }
        if (window.pictureRefresh === "history-gone") answer.display.history.unavailable = place;
        if (window.pictureRefresh === "backlog-unreadable") answer.display.project.backlog.preview.error = "This backlog file could not be read.";
        if (window.pictureRefresh === "backlog-gone") {
          const backlog = answer.display.project.backlog;
          backlog.rows = [];
          delete backlog.preview;
        }
        return Response.json(answer);
      }
      case "/dashboard/answer":
        if (options.method !== "POST" || JSON.parse(options.body).need !== fixture.question) throw Error("Unexpected answer");
        answered = true;
        return new Response(null, {status:204});
      case "/dashboard/pin":
        if (options.method !== "POST" || !JSON.parse(options.body).pinned) throw Error("Unexpected pin");
        pinned = true;
        return new Response(null, {status:204});
      case "/dashboard/letter":
        if (state.letterUnavailable) return Response.json({code:"unavailable", detail:"Could not read this letter. Try again."}, {status:503});
        return Response.json({text:"Which card brands do we accept?\n\nThe test receipt is in Documents.\n\nPlease check the payment form."});
      case "/dashboard/limits": {
        const accounts = [...subscription.accounts];
        if (state.longAccounts) {
          for (let index = 1; index <= 16; index++) accounts.push({name:"Container account " + index, kind:"container"});
        }
        return Response.json({read_at:fixture.readings[""].data.read_at, subscriptions:[{...subscription, accounts}]});
      }
      case "/dashboard/file":
        if (place.endsWith(".png")) return new Response(Uint8Array.from(atob(image), char => char.charCodeAt(0)), {headers:{"Content-Type":"image/png"}});
        if (place.endsWith(".wav")) {
          const header = Uint8Array.from(atob("UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YQAAAAA="), char => char.charCodeAt(0));
          return new Response(header, {headers:{"Content-Type":"audio/wav"}});
        }
        if (place.endsWith(".html")) return Response.json({box:"dt-" + "0".repeat(64)});
        return Response.json({parts:[["p", null, "The file opened."]]});
      default: throw Error("Unexpected dashboard route " + url.pathname);
    }
  };
}

function matrix(phone) {
  const states = [];
  function add(name, selection, steps, ready, options = {}) {
    states.push({name, selection, steps, ready, ...options});
  }
  const fold = id => phone ? [["fold", button("fold:" + id)]] : [];
  const click = id => ["click", button(id)];
  const visible = selector => ["visible", selector];
  const text = (selector, value) => ["text", selector, value];
  const projectCard = click("card:" + shop);
  const request = [...fold("needs-you"), click("need:" + question)];
  const inbox = [...fold("inbox"), click(letter)];
  const wholeLetter = [...inbox, ...(phone ? [click("whole-" + letter)] : [])];
  const letterText = text(phone ? ".letter-page" : ".letter-row .letter-text", "Please check the payment form.");
  const storyText = text(".window-story .story-paragraph", "The receipts still need a review.");
  const runText = value => text(phone ? ".run-inline .purpose" : ".run-inline .new", value);
  const limits = [...fold("limits"), click("quota:desk")];
  const now = fold("now");
  const run = "run:card-form-1";
  const older = "need:" + all.data.needs.find(need => need.older).id;
  const guardianRun = "run:receipts-1";
  const goal = readings[project + "/goals"].display.project.goals_page.rows[0].id;

  add("all-closed", "all", [], visible("#view.aw"));
  add("all-request", "all", request, text(".need-inline .need-body", "Two checks remain."));
  add("all-letter", "all", wholeLetter, letterText);
  add("all-letter-unavailable", "all", wholeLetter, text(phone ? ".letter-page" : ".letter-row .opens-body", "Could not read this letter."), {letterUnavailable:true});
  if (phone) add("all-letter-short", "all", inbox, text(".letter-row .letter-start", "The test receipt is in Documents."));
  add("all-project", "all", [...now, ...(phone ? [projectCard] : [])], visible(".now-inline .overview-link"));
  add("all-story", "all", [...now, ...(phone ? [projectCard] : []), click(shop + "/" + story)], storyText);
  add("all-run", "all", [...now, ...(phone ? [projectCard] : []), click(shop + "/" + run)], runText("Customers cannot pay by card."));
  if (!phone) {
    add("all-project-collapsed", "all", [projectCard], visible(button("card:" + shop) + '[aria-expanded="false"]'));
    add("all-late-run", "all", [click(shop + "/" + run)], text(".run-inline .new", "Late by"), {lateRun:true});
    add("all-run-to-milestone", "all", [click(shop + "/" + run), click("show:" + run)], text(".plan .opens-body", "Check payment"), {runRoadmap:true});
  }
  if (phone) add("all-accounts", "all", fold("accounts"), visible(".overview .at-row"));
  add("all-limits", "all", limits, visible(".limits .ab[aria-expanded=true] .accs"));
  add("all-limits-long", "all", limits, text(".accs", "Container account 16"), {longAccounts:true});
  add("all-quiet", "all", [], text("#view", "Nothing is running."), {variant:"quiet"});
  add("all-inbox-unreadable", "all", fold("inbox"), text(".inbox-section", "Not known"), {variant:"inbox-unreadable"});

  add("project-closed", shop, [], visible("#view.overview:not(.aw, .guardian-overview)"));
  add("project-request", shop, request, text(".need-inline .need-body", "Two checks remain."));
  add("project-letter", shop, wholeLetter, letterText);
  add("project-story", shop, [...now, click("now/" + story)], storyText);
  add("project-run", shop, [...now, click("now/" + run)], runText("Customers cannot pay by card."));
  add("project-milestone", shop, [...fold("milestone"), click(milestone)], text(phone ? ".list-preview" : ".plan .opens-body", "Check payment"));
  add("project-goal", shop, [...fold("goals"), click(goal)], text(phone ? ".list-preview" : ".plan .opens-body", "Payment"));
  if (!phone) {
    const waitingGoal = readings[project].display.project.in_work?.goals?.find(row => row.title === "Improve confirmations");
    if (waitingGoal) add("project-goal-waiting", shop, [click(waitingGoal.id)], text(".plan .opens-body", "Waiting for:"));
    const otherMilestone = readings[project].display.project.in_work?.milestones?.find(row => row.title === "Refunds");
    if (otherMilestone) add("project-milestone-other", shop, [click(otherMilestone.id)], text(".plan .opens-body", "Set up refunds"));
    add("project-run-to-milestone", shop, [click("now/" + run), click("show:" + run)], text(".plan .opens-body", "Check payment"), {runRoadmap:true});
  }
  add("project-one-milestone", shop, [], text("#view", "Payment"), {variant:"one"});
  add("project-several-milestones", shop, [], text(".in-work", "Refunds"));
  add("project-no-goal", "project:" + fixture.garden, [], text("#view", phone ? "market" : "No goal in work"), {variant:"no-goal"});
  add("project-roadmap-unavailable", shop, [], text("#view", "Roadmap not available"), {variant:"roadmap-unavailable"});

  add("guardian-closed", guardian, [], visible("#view.guardian-overview"));
  add("guardian-request", guardian, request, text(".need-inline .need-body", "Two checks remain."));
  add("guardian-story", guardian, [...fold("windows"), click("window/" + story)], storyText);
  add("guardian-project", guardian, [...now, ...(phone ? [click("card:" + project)] : [])], visible(".now-inline .overview-link"));
  add("guardian-run", guardian, [...now, ...(phone ? [click("card:" + project)] : []), click("group:" + project + "/" + guardianRun)], runText("Customers need it."));
  add("guardian-letter", guardian, wholeLetter, letterText);
  add("guardian-older", guardian, [click("older")], text(".older-needs .opens-body", "Read the older notes"));
  add("guardian-older-request", guardian, [click("older"), click(older)], visible(".older-needs .need-body"));
  add("guardian-needs-repair", guardian, [], text(".who", "Repair the Guardian registration."), {variant:"repair"});

  const shelf = page => shop + "/" + page;
  const forPage = page => readings[project + "/" + page].display;
  const goals = forPage("goals").project.goals_page;
  function detail(name, page, row, steps = [], ready = text(".list-preview", row.title)) {
    add(name, shelf(page), [click(row.id), ...steps], ready);
  }
  for (const page of ["goals", "backlog", "history", "documents", "artifacts"]) {
    add(page + "-closed", shelf(page), [], visible(".list-rows"));
  }
  for (const filter of goals.filters) {
    add("goals-filter-" + filter.id, shelf("goals"), [click("filter:" + filter.id)], visible(button("filter:" + filter.id) + '[aria-pressed="true"]'));
  }
  for (const [name, title, body] of [
    ["goal", "Open the spring shop", "Check payment"], ["standalone", "Tidy labels", phone ? "Closing steps" : "Its tasks are planned when it starts."],
    ["paused", "Polish receipts", "After launch"], ["waiting", "Improve confirmations", "Copy review"],
  ]) {
    detail("goals-" + name, "goals", goals.rows.find(row => row.title === title), [], text(".list-preview", body));
  }
  const backlog = forPage("backlog").project.backlog.rows[0];
  detail("backlog-item", "backlog", backlog, [], text(".list-preview", "Wait for launch"));
  detail("backlog-item-gone", "backlog", backlog, [["refresh", "backlog-gone"]], text("#notice", "no longer in the Backlog"));
  detail("backlog-file-unreadable", "backlog", backlog, [["refresh", "backlog-unreadable"]], text(".list-preview", "This backlog file could not be read."));
  const history = forPage("history").history.rows;
  const done = history.find(row => row.value === "done");
  detail("history-item", "history", done, [], text(".list-preview", "Saved summary."));
  detail("history-removed-item", "history", history.find(row => row.value === "removed"), [], text(".list-preview", "Why it was removed"));
  detail("history-file-unreadable", "history", done, [["refresh", "history-unreadable"]], text(".preview-loading", "This history file could not be read."));
  detail("history-file-gone", "history", done, [["refresh", "history-gone"]], text("#notice", "no longer shown"));
  add("history-custom-dates", shelf("history"), [click("filter:custom")], visible(".history-range input"));

  for (const page of ["documents", "artifacts"]) {
    const row = forPage(page)[page].rows[0];
    detail(page + (page === "documents" ? "-folder" : "-pack"), page, row);
    for (const file of row.files) {
      const ready = {
        text:text(".file-content", "The file opened."), picture:["image", ".file-content img"],
        page:["frame", ".file-content iframe"], sound:visible(".file-content audio"),
      };
      detail(page + "-" + file.kind, page, row, [click("detail:file:" + file.address)],
        ready[file.kind]);
    }
    if (!phone) {
      const file = row.files[0];
      detail(page + "-large", page, row, [click("detail:file:" + file.address), click("large-view")], visible("body.large-view .file-content"));
    }
    for (const [name, query] of [["match", row.title], ["no-match", "No matching filename"]]) {
      add(page + "-search-" + name, shelf(page), [["fill", ".pack-search", query]],
        name === "match" ? visible(button(row.id)) : text(".list-rows", "Nothing found."));
    }
  }
  const pack = forPage("artifacts").artifacts.rows[0];
  add("artifacts-pinned", shelf("artifacts"), [click("pin:" + pack.address), click("filter:pinned")],
    visible(button("filter:pinned") + '[aria-pressed="true"]'));
  if (phone) add("frame-menu", "all", [["click", "#phone-control"]], visible("body.phone-menu-open"));
  add("frame-sign-in", "all", [], visible("#signin form"), {outside:true, signIn:true});
  add("frame-signed-in", "all", phone ? [["click", "#phone-control"]] : [], text("#signed", "My phone"), {outside:true});
  add("frame-answer-sent", "all", [...request, click("detail:answer:" + question + "/0")], text(".said", "✓ Done"));
  add("frame-stale", "all", [["refresh", "stale"]], text("#status", "The dashboard is not up to date."));
  return states;
}

async function until(check, message, timeout = 3000) {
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

function onPage(action, selector, value) {
  if (action === "refresh") {
    if (!document.querySelector("#view h1") || reading) return false;
    window.pictureRefresh = selector;
    return read().then(() => true);
  }
  const shown = node => node.checkVisibility() && node.getClientRects().length;
  const node = [...document.querySelectorAll(selector)].find(node => shown(node) && (action !== "text" || node.textContent.includes(value)));
  if (!node) return false;
  if (action === "frame") return node.src.includes("/dashboard/box?");
  if (action === "image") return node.complete && node.naturalWidth > 0;
  if (action === "visible" || action === "text") return true;
  if (action === "fold" && node.parentElement.open) return true;
  node.scrollIntoView({block:"nearest", inline:"nearest"});
  if (action === "fill") {
    node.value = value;
    node.dispatchEvent(new Event("input", {bubbles:true}));
  } else node.click();
  return true;
}

const profile = await mkdtemp(join(output, "chrome-"));
let framesServed = 0;
const server = createServer((request, response) => {
  if (request.url.startsWith("/dashboard/box?")) {
    response.setHeader("Content-Type", "text/html; charset=utf-8");
    response.end("<p>HTML file opened.</p>");
    framesServed++;
    return;
  }
  response.setHeader("Content-Type", "text/html; charset=utf-8");
  response.end(template.replace("{outside}", request.url.startsWith("/outside/") ? "true" : "false"));
});
server.listen(0, "127.0.0.1");
await once(server, "listening");
const browser = spawn(chrome, [
  "--headless", "--disable-gpu", "--disable-extensions", "--no-first-run", "--no-default-browser-check",
  "--disable-partial-raster", "--disable-threaded-animation",
  "--disable-background-networking", "--remote-debugging-port=0", "--user-data-dir=" + profile, "about:blank",
], {stdio:"ignore", windowsHide:true});
const failures = [], pictures = new Set();
try {
  const activePort = await until(() => readFile(join(profile, "DevToolsActivePort"), "utf8").catch(() => null), "Chrome did not start", 120000);
  const origin = "http://127.0.0.1:" + server.address().port;
  const [port] = activePort.split("\n");
  const tabs = await (await fetch("http://127.0.0.1:" + port + "/json/list")).json();
  const {server:socket, send} = connect(tabs.find(tab => tab.type === "page").webSocketDebuggerUrl);
  await once(socket, "open");
  const evaluate = async expression => {
    const result = await send("Runtime.evaluate", {expression, returnByValue:true, awaitPromise:true});
    return result.exceptionDetails ? false : result.result.value;
  };
  try {
    await send("Page.enable");
    await send("Emulation.setTimezoneOverride", {timezoneId:"UTC"});
    for (const [width, height] of [[390, 844], [1400, 900]]) {
      await send("Emulation.setDeviceMetricsOverride", {width, height, deviceScaleFactor:1, mobile:false});
      for (const state of matrix(width === 390)) {
        const name = state.name + "-" + width + "x" + height + ".png";
        const setup = "(" + installFixture + ")(" + [fixture, state, subscription, image].map(value => JSON.stringify(value)).join(",") + ");";
        const {identifier} = await send("Page.addScriptToEvaluateOnNewDocument", {source:setup});
        try {
          const previousFrames = framesServed;
          const path = (state.outside ? "/outside/" : "/local/") + name;
          await send("Page.navigate", {url:origin + path});
          await until(() => evaluate("location.pathname === " + JSON.stringify(path) + " && document.readyState === 'complete'"), "Page did not load", 120000);
          for (const step of [...state.steps, state.ready]) {
            const expression = "(" + onPage + ")(..." + JSON.stringify(step) + ")";
            await until(() => evaluate(expression), step.join(" "));
          }
          if (state.ready[0] === "frame") await until(() => framesServed > previousFrames, "HTML file did not load");
          await evaluate(`(async () => {
            await document.fonts.ready;
            const finite = document.getAnimations().filter(animation => Number.isFinite(animation.effect.getComputedTiming().endTime));
            await Promise.allSettled(finite.map(animation => animation.finished));
            await new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)));
          })()`);
          // wait-ok: Chrome paints its native audio controls after the document's animation frames.
          if (state.ready[1] === ".file-content audio") await delay(300);
          const {data} = await send("Page.captureScreenshot", {format:"png"});
          const bytes = Buffer.from(data, "base64");
          if (bytes.readUInt32BE(16) !== width || bytes.readUInt32BE(20) !== height) throw Error("Wrong screenshot size");
          await writeFile(join(output, name), bytes);
          pictures.add(name);
          if (compare) {
            const before = await readFile(join(compare, name)).catch(() => null);
            if (!before?.equals(bytes)) failures.push(name + (before ? ": pixels differ" : ": missing from comparison"));
          }
        } catch (error) {
          failures.push(name + ": state not reached (" + error.message + ")");
        } finally {
          await send("Page.removeScriptToEvaluateOnNewDocument", {identifier});
        }
      }
    }
  } finally {
    await send("Browser.close").catch(() => {});
    socket.close();
  }
} finally {
  server.close();
  if (browser.exitCode === null) {
    const exited = once(browser, "exit");
    browser.kill();
    await exited;
  }
  await rm(profile, {recursive:true, force:true, maxRetries:5, retryDelay:200});
}
if (compare) {
  for (const name of await readdir(compare)) {
    if (name.endsWith(".png") && !pictures.has(name)) failures.push(name + ": missing from this run");
  }
}
for (const failure of failures) console.error(failure);
console.log(pictures.size + (compare ? " pictures compared" : " pictures captured") + ", " + failures.length + " failures");
process.exitCode = failures.length ? 1 : 0;
