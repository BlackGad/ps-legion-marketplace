# The browser script of the dashboard, run in Node with a stand-in page and service.
import json
import os
import re
import shutil
import subprocess
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import replace
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import urlencode

import httpx
import pytest
from app_fakes import make_link
from dashboard_home import (
    GOAL,
    MILESTONE,
    DashboardHome,
    drawn_home,
)
from fastapi.testclient import TestClient
from legion.console._style import COLORS
from legion.core._home import repo_key
from legion.core._launch_writer import publish_launch
from legion.host._dashboard_door import PAGE
from legion.host._health import Health
from legion.host._service_state import ServiceState
from legion.services.dashboard._tokens import TokenStore
from legion.services.post.letters import Mailbox, Manifest, Reader
from missing_safe import MissingSafe
from post_fixtures import open_test_app, open_test_post
from pydantic import SecretStr
from strategy_fixtures import (
    SMALL_GOAL,
    item,
    write_json,
    write_tasks,
)
from test_dashboard import (
    ARTIFACT_NAME,
    PACK,
    ROADMAP_DAMAGE_CASES,
    archive_work,
    artifact,
    attach_pack,
    browser_read,
    commit_document,
    damaged_roadmap,
    document_git,
)

# Every unknown part of the page accepts anything. The stand-in tracks storage, requests and history.
STAND_IN = r"""
const anything = () => new Proxy(function () {}, {
  get: (own, key) => key === Symbol.toPrimitive ? () => "" : key === Symbol.iterator ? function* () {} : key in own && key !== "name" ? own[key] : (own[key] = anything()),
  apply: () => anything(),
});
const scenario = JSON.parse(require("node:fs").readFileSync(process.argv[2], "utf8"));
const status = {textContent: ""}, stored = new Map(Object.entries(scenario.stored)), requests = [];
const page = anything();
const shell = anything();
const sidebar = anything(), mainNode = {scrollTop:0, getBoundingClientRect: () => ({top:56,bottom:844}), prepend: node => { node.parentElement = mainNode; }};
const edge = {attributes: {}, setAttribute(name, value) { this.attributes[name] = Number(value); }, setPointerCapture() {}, focus() { page.activeElement = this; }};
const body = {clientWidth: scenario.viewport ?? 1600, style: anything(), dataset: {}, closest: () => null};
const bodyClasses = new Set();
body.classList = {
  toggle: (name, on) => on ? bodyClasses.add(name) : bodyClasses.delete(name),
};
page.body = body;
shell.querySelector = selector => {
  if (selector === ".limits-place") return made.findLast(node => node.className === "limits-place" && within(node, shell));
  if (selector === ".list-view") return shellChildren.find(node => node.className === "list-view");
  if (selector === ".list-preview") return made.findLast(node => node.className === "list-preview" && within(node, shell));
  if (selector === '.list-rows [aria-expanded="true"]') return made.slice(shown).find(node =>
    node.attributes["aria-expanded"] === "true" && made.some(list => list.className === "list-rows" && within(node, list)));
  return selector.startsWith(".list-") ? made.slice(shown).find(node =>
    node.className === selector.slice(1) || (selector.includes("aria-expanded") && node.attributes["aria-expanded"] === "true")) : null;
};
const notice = {textContent: ""}, clicked = [], focused = [];
page.querySelector = selector => selector === "#status" ? status : selector === "#notice" ? notice : selector === "#view" ? shell : anything();
const made = [], textNodes = [], said = [];
const released = [];
URL.revokeObjectURL = url => released.push(url);
let signedBack;
const signNodes = Object.fromEntries(["#signin", "#signin form", "#token", "#sign-in", "#sign-error", "#sign-warning", "#signed", "#signed-name", "#sign-out"]
  .map(name => [name, {hidden:true, value:"", textContent:""}]));
mainNode.prepend(signNodes["#signed"]);
const phoneNodes = Object.fromEntries(["#phone-bar", "#phone-control", "#phone-title", "#phone-owner", "#phone-counts"]
  .map(name => [name, anything()]));
phoneNodes["#phone-control"].dataset.id = "menu";
phoneNodes["#phone-control"].focus = () => focused.push("menu");
// As in a browser, only a visible, enabled field takes the keyboard, and disabling it takes the keyboard away.
signNodes["#token"].focus = function () { this.focused = !this.disabled && !signNodes["#signin"].hidden; };
const findPageNode = page.querySelector;
const pageNodes = {nav:sidebar, main:mainNode, "#nav-edge": edge, ...signNodes, ...phoneNodes};
page.querySelector = selector => selector.startsWith("#kind-") ? {content:{cloneNode: () => "[" + selector.slice(6) + " icon]"}}
  : pageNodes[selector] || findPageNode(selector);
// Only what was made since the page was last emptied is on it.
let shown = 0, navStart = 0;
sidebar.replaceChildren = () => { navStart = made.length; };
sidebar.append = node => { node.parentElement = sidebar; };
sidebar.querySelector = selector => selector === "[aria-current]" ? made.slice(navStart).find(node => node.attributes["aria-current"] === "page") : null;
let shellChildren = [];
Object.defineProperty(shell, "children", {get: () => shellChildren});
shell.append = node => { shellChildren.push(node); node.parentElement = shell; };
shell.removeChild = node => {
  shellChildren = shellChildren.filter(child => child !== node);
  node.parentElement = null;
  shown = made.length;
};
const searchInput = () => shellChildren.find(node => node.tag === "input" && !node.hidden);
page.querySelectorAll = selector => {
  // A removed element is not found, as in a browser.
  const onPage = node => within(node, sidebar) || within(node, shell);
  if (selector === "[data-id]") return [phoneNodes["#phone-control"], ...made.slice(navStart).filter(onPage), ...shellChildren, ...made.slice(0, navStart).filter(node => within(node, shell))];
  return [];
};
page.hidden = false;
page.activeElement = {dataset: {id: scenario.focus}, closest: () => null};
globalThis.getSelection = () => ({isCollapsed: true});
const dateEditors = new Map();
page.createElement = tag => {
  const node = made[made.push(anything()) - 1];
  node.tag = tag;
  if (tag === "input") node.value = "";
  node.attributes = {};
  node.setAttribute = (name, value) => { node.attributes[name] = value; };
  node.getAttribute = name => node.attributes[name];
  node.cloneNode = () => {
    const copy = page.createElement(tag);
    copy.textContent = node.textContent;
    copy.className = node.className;
    return copy;
  };
  if (scenario.fileRefresh && tag === "div") {
    let text;
    Object.defineProperty(node, "textContent", {
      get: () => text,
      set: value => {
        // A shorter body can clamp the preview's scroll position during replacement.
        if (node.fileBody === true) fileScroller().scrollTop = 0;
        if (value === "Loading…") node.fileBody = true;
        text = value;
      },
    });
  }
  node.append = (...children) => {
    for (const child of children) {
      if (typeof child === "string") { textNodes.push([tag, child]); said.push([node, child]); }
      else if (made.includes(child)) child.parentElement = node;
    }
  };
  node.removeChild = child => { child.parentElement = null; };
  node.remove = () => { node.parentElement = null; };
  node.replaceChildren = () => { for (const child of node.childNodes) child.remove(); };
  node.querySelector = selector => selector === "iframe" ? node.childNodes.find(child => child.tag === selector)
    : node.className === "list-preview" ? made.findLast(child => within(child, node) && String(child.className).split(" ").includes(selector.slice(1)))
    : node.className === "list-view" ? made.findLast(child => child.parentElement === node && child.className === selector.slice(1))
    || (selector.includes("aria-expanded") && made.slice(shown).find(child => within(child, node) && child.attributes["aria-expanded"] === "true")) || null : anything();
  Object.defineProperty(node, "childNodes", {get: () => made.filter(child => child.parentElement === node)});
  Object.defineProperty(node, "children", {get: () => node.childNodes});
  node.closest = selector => {
    if (selector === "nav") return within(node, sidebar) ? sidebar : null;
    if (selector === ".pack-row" && node.parentElement?.className === "pack-row") return node.parentElement;
    if (selector.startsWith("details:not") && node.tag !== "summary") {
      return made.find(parent => parent.tag === "details" && parent.open === false && within(node, parent));
    }
    return null;
  };
  node.focus = () => {
    focused.push(node.dataset.id);
    if (scenario.findSteps) page.activeElement = node;
  };
  node.getBoundingClientRect = () => ({top:120,bottom:164});
  node.scrollIntoView = options => (node.attributes["aria-current"] ? navScrolls : pinScrolls).push([node.dataset.id, options]);
  return node;
};
globalThis.document = page;
page.createElementNS = (_namespace, tag) => page.createElement(tag);
globalThis.window = anything();
let hashchange, resize, popstate;
const keyHandlers = [], messageHandlers = [];
window.addEventListener = (name, handler) => {
  if (name === "hashchange") hashchange = handler;
  if (name === "resize") resize = handler;
  if (name === "popstate") popstate = handler;
  if (name === "keydown") keyHandlers.push(handler);
  if (name === "message") messageHandlers.push(handler);
};
const local = new Map(Object.entries(scenario.local ?? {}));
globalThis.localStorage = {getItem: key => local.get(key) ?? null, setItem: (key, value) => local.set(key, value), removeItem: key => local.delete(key)};
globalThis.sessionStorage = {getItem: key => stored.get(key) ?? null, setItem: (key, value) => stored.set(key, value), removeItem: key => stored.delete(key)};
globalThis.location = {hash: scenario.hash, pathname: "/dashboard", protocol: scenario.plainHttp ? "http:" : "https:"};
const historyEntries = scenario.historyEntries ?? [[null, "/previous"], [null, location.pathname + location.hash]];
let historyIndex = historyEntries.length - 1;
const traversals = [];
const traverse = step => traversals.push(new Promise(resolve => setImmediate(() => {
  const next = historyIndex + step;
  if (historyEntries[next]) {
    historyIndex = next;
    if (next > 0) popstate?.({state:history.state});
  }
  resolve();
})));
const settleHistory = async () => { while (traversals.length) await traversals.shift(); };
globalThis.history = {
  get state() { return historyEntries[historyIndex][0]; },
  replaceState(state, _, url = historyEntries[historyIndex][1]) {
    historyEntries[historyIndex] = [state, url];
    location.hash = new URL(url, "https://fixture.example").hash;
  },
  pushState(state, _, url = historyEntries[historyIndex][1]) {
    historyEntries.splice(++historyIndex, Infinity, [state, url]);
  },
  back: () => traverse(-1),
  forward: () => traverse(1),
};
globalThis.setTimeout = () => 0;
let releaseFile;
const pinRequests = [];
const fileScroller = () => activeFile?.scroller || mainNode;
const pinScrolls = [];
const navScrolls = [];
const refusalHeaders = {get: name => name === "Legion-Token-Store" ? scenario.storeHeader ?? null : "1"};
const held = [];
let releaseAnswer, answerRequest, disabledAnswers, answerNoticeBeforeRead;
globalThis.fetch = async (path, options) => {
  requests.push([path, options.headers.Authorization]);
  if (scenario.service === "gone") throw new TypeError("gone");
  if (path === "/dashboard/key" && options.headers.Authorization === "Bearer fresh") return {ok: true, status: 200, json: async () => ({key: "new-key"})};
  if (path === "/dashboard/limits" && scenario.quota) return {ok: true, status: 200, json: async () => scenario.quota};
  if (path === "/dashboard/answer") {
    answerRequest = [path, options.method, options.referrerPolicy, options.body ?? null];
    await new Promise(resolve => { releaseAnswer = resolve; });
    if (scenario.answerAfter) scenario.answer = scenario.answerAfter;
    if (scenario.answerStatus === "lost") throw new TypeError("Connection lost");
    return {status:scenario.answerStatus, headers:refusalHeaders, json:async () => ({code:"conflict", detail:"Another answer was sent first. Nothing more was sent. ✓ Done"})};
  }
  if (path.startsWith("/dashboard/pin")) {
    pinRequests.push([path, options.method, options.referrerPolicy, options.body ?? null]);
    if (scenario.pinAnswer) {
      scenario.answer = scenario.pinAnswer;
      return {ok:true, status:204};
    }
    return {ok:false, status:409};
  }
  if (path.startsWith("/dashboard/letter?")) {
    const [status, body] = scenario.letter;
    return {ok: status === 200, status, json: async () => body};
  }
  if (path.startsWith("/dashboard/file")) {
    const refresh = scenario.fileRefresh && requests.filter(([url]) => url.startsWith("/dashboard/file")).length > 1;
    if ((scenario.holdFile && !releaseFile) || refresh) {
      const status = await new Promise(resolve => { releaseFile = resolve; });
      if (status) return {ok: false, status};
    }
    if (scenario.fileProblem && requests.filter(([url]) => url.startsWith("/dashboard/file")).length > 1) {
      return {ok:false, status:413, json:async () => ({code:"too_large", detail:scenario.fileProblem})};
    }
    if (scenario.box) return {ok:true, status:200, headers:{get:() => "application/json"}, json:async () => ({box:scenario.box})};
    if (scenario.media) return {ok:true, status:200, headers:{get:() => scenario.media}, blob:async () => new Blob(["fixture"], {type:scenario.media})};
    return {ok: true, status: 200, json: async () => ({parts: [["p", null, refresh ? "Updated fixture" : path.endsWith("next.txt") ? "Next fixture" : "Opened fixture"]]})};
  }
  if (scenario.holdReads) await new Promise(resolve => held.push(resolve));
  const refused = scenario.refused?.[options.headers.Authorization];
  if (refused) return {ok: false, status: refused, headers: refusalHeaders};
  const answer = scenario.answer;
  if (answer && path.startsWith("/dashboard/view")) {
    return {ok: true, status: 200, headers: {get: () => "1"}, json: async () => answer};
  }
  return {ok: false, status: scenario.service, headers: refusalHeaders};
};
const projects = () => made.filter(node => node.className === "owner-name project" && within(node, shell)).map(node => node.textContent);
const strings = name => made.map(node => node[name]).filter(value => typeof value === "string");
const descriptions = () => made.filter(node => node.className === "description muted").map(node => node.textContent);
const findResults = [];
const within = (node, parent) => node === parent || (made.includes(node) && within(node.parentElement, parent));
// The clicks follow the first drawing, in the order given.
process.once("beforeExit", async () => {
  if (scenario.late) {
    scenario.answer = scenario.late;
    read();
  }
  if (scenario.detailAnswer) scenario.answer = scenario.detailAnswer;
  if (scenario.pin) {
    const button = made.findLast(node => node.dataset.id === scenario.pin);
    if (button) {
      page.activeElement = button;
      button.closest = selector => selector === ".pack-row" ? button.parentElement : null;
      await button.onclick({detail: scenario.pinDetail});
      await new Promise(resolve => setImmediate(resolve));
      if (scenario.secondPin) await find(scenario.secondPin).onclick({detail: 2});
    }
  }
  for (const [action, value] of scenario.signSteps || []) {
    // A browser passes no click or key to a disabled control. A script or password manager can still fill it.
    if (action === "fill") signNodes["#token"].value = value;
    else if (action === "answer") {
      scenario.holdReads = false;
      held.splice(0).forEach(resolve => resolve());
    }
    else if (action === "repair") delete scenario.refused;
    else if (action === "sign-out") signNodes["#sign-out"].onclick();
    else if (!signNodes["#token"].disabled) {
      signNodes["#token"].value = value;
      signNodes["#signin form"].onsubmit({preventDefault() {}});
    }
    await new Promise(resolve => setImmediate(resolve));
  }
  for (const id of scenario.click) {
    const target = made.findLast(node => node.dataset.id === id);
    if (target.tag === "summary") {
      target.parentElement.open = !target.parentElement.open;
      target.parentElement.ontoggle();
    } else target.onclick();
  }
  if (scenario.pressAnswer) {
    const sending = find(scenario.pressAnswer).onclick();
    if (scenario.signBack) {
      signNodes["#sign-out"].onclick();
      signNodes["#token"].value = scenario.signBack;
      signNodes["#signin form"].onsubmit({preventDefault() {}});
      for (let turn = 0; turn < 5; turn++) await new Promise(resolve => setImmediate(resolve));
      signedBack = signNodes["#signin"].hidden && !signNodes["#signed"].hidden;
    }
    disabledAnswers = made.slice(shown).filter(node => node.tag === "button" && node.parentElement.className === "answers").map(node => node.disabled);
    scenario.holdReads = true;
    releaseAnswer();
    await sending;
    answerNoticeBeforeRead = notice.textContent;
    scenario.holdReads = false;
    held.splice(0).forEach(resolve => resolve());
    await new Promise(resolve => setImmediate(resolve));
  }
  for (const [action, value] of scenario.findSteps || []) {
    let prevented = false;
    const input = searchInput();
    const before = requests.length;
    if (action === "query" && input) {
      input.focus();
      page.activeElement = input;
      input.value = value;
      input.oninput();
    } else if (action === "caret") {
      input.selectionStart = input.selectionEnd = value;
    } else if (action === "date") {
      const [id, day] = value;
      const field = find(id);
      if (!dateEditors.has(id)) dateEditors.set(id, field);
      field.focus();
      field.value = day;
      field.validity = {valid:day >= field.min && day <= field.max};
      field.oninput();
    } else if (action === "tag") {
      made.slice(shown).find(node => node.tag === "button" && node.textContent === value)?.onclick();
    } else if (action === "open") {
      const target = find(value);
      page.activeElement = target;
      target.onclick();
    } else if (action === "open-after-close") {
      find("close-preview").onclick();
      await Promise.resolve();
      find(value).onclick();
    } else if (action === "pin") {
      await find(value).onclick({detail:1});
      await new Promise(resolve => setImmediate(resolve));
    } else if (action === "focus") {
      page.activeElement = find(value);
      page.activeElement.focus();
    } else if (action === "back" || action === "forward") {
      history[action]();
      await settleHistory();
    } else if (action === "settle-history") {
      await settleHistory();
    } else if (action === "scroll-main") {
      mainNode.scrollTop = value;
    } else if (action === "scroll-preview") {
      shell.querySelector(".list-preview").scrollTop = value;
    } else if (action === "double-file") {
      made.findLast(node => node.dataset.id === value && within(node, shell)).onclick({detail:2});
    } else if (action === "key") {
      const event = {key:value, preventDefault() { prevented = this.defaultPrevented = true; }};
      keyHandlers.forEach(handler => handler(event));
    } else if (action === "frame-message") {
      await new Promise(resolve => setImmediate(resolve));
      const frame = activeFile.body.querySelector("iframe");
      const [sender, data] = value;
      messageHandlers.forEach(handler => handler({source:sender === "file" ? frame.contentWindow : {}, origin:"null", data}));
    } else if (action === "resize") {
      body.clientWidth = value;
      // A browser can blur the toggle when the phone layout hides it, before resize runs.
      if (value <= 700 && page.activeElement.dataset.id === "large-view") page.activeElement = body;
      resize();
    } else if (action === "sign-out") {
      signNodes["#sign-out"].onclick();
    } else if (action === "refresh") {
      await new Promise(resolve => setImmediate(resolve));
      scenario.answer = value;
      await read();
    } else if (action === "compose") {
      input.composing = true;
    } else if (action === "commit") {
      input.value = value;
      input.composing = false;
      input.oninput();
    }
    const visible = made.slice(shown);
    findResults.push({
      query: searchInput()?.value ?? null,
      sameInput: searchInput() === input,
      caret: input?.selectionStart,
      packs: visible.filter(node => String(node.dataset.id).startsWith("pack:") && node.parentElement.hidden !== true).map(node => node.dataset.id.split("/").at(-1)),
      documents: visible.filter(node => String(node.dataset.id).startsWith("document:") && node.hidden !== true).map(node => node.dataset.id),
      empty: visible.some(node => node.textContent === "Nothing found." && node.hidden !== true),
      allBox: visible.some(node => node.textContent === "All" && node.parentElement.hidden !== true),
      requests: requests.length - before,
      now: visible.filter(node => String(node.dataset.id).startsWith("now/run:")).map(node => node.dataset.id),
      nowOpen: visible.find(node => node.dataset.id === "fold:now")?.parentElement.open,
      days: visible.filter(node => typeof node.dataset.day === "string").map(day => made.find(node => node.parentElement === day && node.tag === "h2")?.textContent),
      dates: ["date:0", "date:1"].map(find).filter(node => node && within(node, shell) && !node.parentElement.parentElement.hidden).map(node => node.value),
      dateEditing: [...dateEditors].map(([id, node]) => [find(id) === node, page.activeElement === node]),
      selection, listFilter, opened: addresses[0]?.source ?? null, focus: focused.at(-1) ?? null,
      inlineOpen: visible.filter(node => node.attributes["aria-expanded"] === "true" && within(node, shell)).map(node => node.dataset.id),
      historyIndex, mainScroll: mainNode.scrollTop, file: activeFile?.address ?? null,
      phoneTitle: phoneNodes["#phone-title"].textContent,
      phoneOwner: phoneNodes["#phone-owner"].textContent,
      expandedOwners: made.slice(navStart).filter(node => node.attributes["aria-expanded"] === "true" && within(node, sidebar)).map(node => node.dataset.id),
      previewScroll: shell.querySelector(".list-preview")?.scrollTop ?? null,
      active: document.activeElement.dataset.id ?? null,
      large: bodyClasses.has("large-view"), largeLabel: find("large-view")?.getAttribute("aria-label") ?? null,
      prevented,
      notice: notice.textContent,
      preview: shell.querySelector(".list-preview")?.childNodes.find(node => node.tag === "h2")?.textContent ?? null,
    });
  }
  if (scenario.backAfterClose) {
    await settleHistory();
    history.back();
    await settleHistory();
  }
  if (scenario.close) closeDetail();
  // A tap on the Now card: the card asks its target which of the named tags it stands in.
  if (scenario.tap) {
    for (const node of made) node.click = () => clicked.push(node.dataset.id);
    made.findLast(node => node.className === "now").onclick({target: {closest: tags => tags.split(", ").includes(scenario.tap) ? {} : null}});
  }
  if (scenario.then || scenario.thenStatus) {
    // Opening details can start its own read. Deliver that before the next polling reply.
    await new Promise(resolve => setImmediate(resolve));
    scenario.answer = scenario.then;
    if (scenario.thenStatus) scenario.service = scenario.thenStatus;
    await read();
  }
  if (scenario.fileRefresh) fileScroller().scrollTop = 900;
  const beforeUpdate = activeFile?.body;
  const beforeParent = beforeUpdate?.parentElement;
  const beforeDraw = made.length;
  if (scenario.after) {
    scenario.answer = scenario.after;
    await read();
  }
  if (scenario.fileRefresh) {
    scenario.detailsKept = beforeUpdate === activeFile?.body && beforeParent === activeFile?.body.parentElement;
    scenario.loadingAgain = made.slice(beforeDraw).some(node => node.className === "file-content" && node.textContent === "Loading…");
    fileScroller().scrollTop = 910;
  }
  if (scenario.failRefresh) {
    releaseFile(500);
    await new Promise(resolve => setImmediate(resolve));
    scenario.fileTextAfterFailure = activeFile?.body.textContent;
    scenario.scrollAfterFailure = fileScroller().scrollTop;
    await read();
  }
  releaseFile?.();
  await new Promise(resolve => setImmediate(resolve));
  if (scenario.flush) setImmediate(() => read());
  if (scenario.closeMedia) {
    await new Promise(resolve => setImmediate(resolve));
    closeDetail();
  }
});
process.on("exit", () => {
  const drawn = {projects: projects(), descriptions: descriptions(), texts: strings("textContent"), links: strings("href"), classes: strings("className")};
  drawn.signs = made.slice(shown).filter(node => node.tag === "svg").map(node => ({
    ...node.attributes,
    parts: made.filter(part => part.parentElement === node).map(part => [part.tag, part.attributes]),
  }));
  drawn.tags = strings("tag");
  drawn.storyParagraphs = made.slice(shown).filter(node => node.className === "story-paragraph")
    .map(node => [node.parentElement.className, [node.textContent, ...node.childNodes.map(child => child.textContent)].filter(text => typeof text === "string").join("")]);
  if (scenario.sidebar) {
    const widths = [];
    const record = () => widths.push([edge.attributes["aria-valuenow"], edge.hidden === true]);
    const press = key => edge.onkeydown?.({key, preventDefault() {}});
    record();
    press("ArrowRight");
    record();
    edge.onpointerdown?.({button:0, pointerId:1, clientX:220, preventDefault() {}});
    edge.onpointermove?.({pointerId:1, clientX:900});
    edge.onlostpointercapture?.({pointerId:1});
    drawn.splitterFocused = page.activeElement === edge;
    record();
    body.clientWidth = 750;
    resize?.();
    record();
    body.clientWidth = 700;
    resize?.();
    record();
    body.clientWidth = 1600;
    resize?.();
    edge.ondblclick?.();
    record();
    press("Home");
    record();
    drawn.widths = widths;
  }
  drawn.badges = made.filter(node => node.tag === "small" && typeof node.parentElement.dataset.id === "string")
    .map(node => [node.parentElement.dataset.id, String(node.textContent), node.className]);
  drawn.folds = made.slice(navStart).filter(node => node.tag === "summary").map(node => [node.dataset.id, node.parentElement.className, node.parentElement.open,
    [node, ...made.filter(child => child.parentElement === node)].map(part => part.textContent).filter(text => typeof text !== "function").join(" ")]);
  drawn.windowTitles = made.filter(node => node.className === "window-title opens-title").map(node => node.title);
  drawn.needsHeading = made.filter(node => node.parentElement?.tag === "h2" && node.parentElement.parentElement?.className === "ask").map(node => [node.dataset.id ?? null, String(node.textContent)]);
  const inDay = day => [...made.filter(node => within(node, day)).map(node => node.textContent), ...said.filter(([node]) => within(node, day)).map(([, text]) => text)];
  drawn.windowProjects = made.slice(shown).filter(node => node.className === "window-projects")
    .map(group => made.filter(node => node.parentElement === group && node.tag === "button").map(node => node.textContent));
  drawn.workerRows = made.slice(shown).filter(node => node.className === "at-row").map(row =>
    [row.tag, ...inDay(row).filter(text => typeof text === "string" || typeof text === "number")]);
  drawn.overseers = made.slice(shown).filter(node => node.className === "at-own").map(row => inDay(row).filter(text => typeof text === "string"));
  drawn.days = made.filter(node => typeof node.dataset.day === "string").map(day => inDay(day).filter(text => typeof text === "string"));
  drawn.released = released;
  drawn.signIn = signNodes["#signin"].hidden ? null : signNodes["#sign-error"].textContent;
  drawn.signedIn = signNodes["#signed"].hidden ? null : signNodes["#signed-name"].textContent;
  drawn.signedInMenu = signNodes["#signed"].parentElement === sidebar;
  drawn.httpWarning = !signNodes["#sign-warning"].hidden;
  drawn.typed = signNodes["#token"].value;
  drawn.keyboard = signNodes["#token"].focused === true && !signNodes["#token"].disabled;
  drawn.disabled = ["#token", "#sign-in"].map(name => signNodes[name].disabled === true);
  drawn.onPage = [shellChildren.length, sidebar.querySelector("[aria-current]") ? 1 : 0];
  drawn.historyEntries = historyEntries;
  drawn.historyIndex = historyIndex;
  drawn.pinRequests = pinRequests;
  drawn.findResults = findResults;
  drawn.pinScrolls = pinScrolls;
  drawn.navScrolls = navScrolls;
  drawn.local = Object.fromEntries(local);
  drawn.navWidth = edge.attributes["aria-valuenow"];
  drawn.stars = made.filter(node => node.className === "pack-pin").map(node => [node.tag, node.attributes["aria-label"], node.attributes["aria-pressed"], node.parentElement.tag]);
  drawn.media = made.filter(node => ["img", "audio", "video", "iframe"].includes(node.tag)).map(node => ({
    tag:node.tag, src:node.src, controls:node.controls === true, autoplay:node.autoplay === true, attributes:node.attributes,
  }));
  drawn.textNodes = textNodes;
  drawn.inlineNodes = made.slice(shown).filter(node => within(node, shell)).map(node => [node.tag, typeof node.className === "string" ? node.className : "", node.textContent]);
  const preview = shell.querySelector(".list-preview");
  drawn.preview = preview ? made.find(node => node.parentElement === preview && node.tag === "h2")?.textContent : null;
  drawn.largeLabel = made.findLast(node => node.dataset.id === "large-view" && within(node, shell))?.attributes["aria-label"] ?? null;
  drawn.goalParts = preview ? made.filter(node => node.parentElement === preview && String(node.className).startsWith("goal-part"))
    .map(node => [node.dataset.id ? String(node.dataset.id) : "", node.className, made.find(child => child.parentElement === node && child.tag === "span")?.textContent]) : [];
  drawn.listRows = made.slice(shown).filter(node => String(node.dataset.id).startsWith("backlog:") && node.tag === "button").map(node => [node.dataset.id, node.attributes["aria-expanded"]]);
  drawn.texts.push(...textNodes.map(([, text]) => text));
  drawn.listStarts = made.filter(node => node.tag === "ol").map(node => node.start).filter(Number.isInteger);
  drawn.anchors = made.filter(node => node.tag === "a").map(node => [node.href, node.target, node.rel]);
  const titles = made.filter(node => node.tag === "h2" && node.parentElement?.className === "list-preview").map(node => node.textContent);
  const letterPage = made.findLast(node => node.className === "letter-page" && within(node, shell));
  const left = {opened: addresses[0]?.source ?? null, previewTitle: titles.at(-1), previewTitles: titles,
    detailTitle: drawn.preview ?? letterPage?.childNodes.find(node => node.tag === "h2")?.textContent ?? null,
    detailNodes: made.filter(node => letterPage && within(node, letterPage)).map(node => [node.tag, typeof node.className === "string" ? node.className : "", node.textContent]),
    historyMessage: preview?.querySelector(".history-loading")?.textContent ?? null,
    notice: notice.textContent, detailsKept: scenario.detailsKept, loadingAgain: scenario.loadingAgain,
    scroll: fileScroller().scrollTop, fileTextAfterFailure: scenario.fileTextAfterFailure, scrollAfterFailure: scenario.scrollAfterFailure,
    selectedFile: made.find(node => node.className === "file-button" && node.attributes["aria-pressed"] === "true" && preview && within(node, preview))?.dataset.id ?? null,
    fileProblem: activeFile?.body.textContent,
    fileRows: made.filter(node => String(node.dataset.id).startsWith("detail:file:")).map(node => node.className), clicked, focused: focused.at(-1) ?? null,
    answerRequest, disabledAnswers, answerNoticeBeforeRead,
    answerGroups: made.slice(shown).filter(node => node.className === "answers" && node.attributes.role === "group").map(node => node.attributes["aria-label"])};
  console.log(JSON.stringify({...drawn, ...left, status: status.textContent, stored: Object.fromEntries(stored), requests, signedBack}));
});
"""
NODE = shutil.which("node")  # Found before a test hides the PATH.
TAB = "legion-dashboard-tab"
RESTARTED = "Legion was probably restarted. Open Dashboard in Legion or run legion dashboard."
KEPT = json.dumps({"key": "old-key", "by": "guardian", "selection": "project:shop"})


def opened(tmp_path: Path, *, hash: str = "", stored: str | None = None, service: int | str = 202, answer: dict | None = None, click: tuple[str, ...] = (), **steps: object) -> dict:
    if NODE is None:
        pytest.skip("Node is not installed")
    script = tmp_path / "page.js"
    source = PAGE.split('<script nonce="{nonce}">', 1)[1].split("</script>", 1)[0]
    script.write_text(STAND_IN + source.replace("{outside}", "true" if steps.get("outside") else "false"), "utf-8")
    scenario = {"hash": hash, "stored": {TAB: stored} if stored else {}, "service": service, "answer": answer, "click": click, **steps}
    input_path = tmp_path / "scenario.json"
    input_path.write_text(json.dumps(scenario), encoding="utf-8")
    found = subprocess.run([NODE, str(script), str(input_path)], capture_output=True, text=True, encoding="utf-8", timeout=30, check=False)
    assert not found.returncode, found.stderr[-1500:]
    return json.loads(found.stdout)


@pytest.mark.integration
def test_diagram_switch_refresh_untrusted_reply_and_timeout(tmp_path: Path) -> None:
    if NODE is None:
        pytest.skip("Node is not installed")
    doubles = r"""
const assert = require("node:assert/strict");
const sent = [], frames = [], sources = [];
const window = new EventTarget();
let alarm, key = "fixture", routeReady = true;
const setTimeout = (run, ms) => (alarm = {run,ms});
const clearTimeout = () => {};
const node = (tag, textContent) => ({
  tag, textContent, children:[], style:{setProperty(){}}, append(child){this.children.push(child);},
  prepend(...children){this.children.unshift(...children);}, replaceWith(box){this.box=box; sources.push(this);},
  setAttribute(name,value){this[name]=value;}, remove(){this.removed=true;}, async decode(){},
  contentWindow:{postMessage(data){sent.push(data);}},
});
const document = {createElement:node, querySelectorAll:()=>sources,
  body:{append(frame){ frames.push(frame); }}};
const element = (tag, parent, text) => { const n=node(tag,text); parent.append(n); return n; };
const button = (parent,id,text,onclick) => Object.assign(element("button",parent,text),{id,onclick});
const request = async () => ({ok:routeReady, json:async()=>({box:"dt-"+"a".repeat(64)})});
const tick = () => new Promise(resolve=>setImmediate(resolve));
const reply = (source, data, origin="null") => window.dispatchEvent(Object.assign(new Event("message"),{source,origin,data}));
"""
    checks = r"""
(async () => {
  const source=node("pre","first"), drawing=drawDiagram(source);
  await tick();
  const [frame]=frames;
  assert.equal(alarm,undefined);
  assert.equal(sent.length,0);
  frame.onload();
  await tick();
  const [first]=sent;
  assert.equal(frame.sandbox,"allow-scripts");
  const picture = {id:first.id,svg:"<svg/>",width:50};
  reply({},picture);
  reply(frame.contentWindow,picture,"https://outside.invalid");
  reply(frame.contentWindow,{...picture,id:0});
  await tick();
  assert.equal(source.box.children[0].textContent,"Loading…");
  reply(frame.contentWindow,picture);
  await drawing;
  const [toggle,shown]=source.box.children;
  assert.equal(shown.children[0].src,"data:image/svg+xml;charset=utf-8,%3Csvg%2F%3E");
  toggle.onclick();
  assert.deepEqual([toggle.textContent,shown.hidden,source.hidden],["Diagram",true,false]);
  sources.shift();
  const fresh=node("pre","first"), redraw=drawDiagram(fresh);
  assert.equal(fresh.box.children[0].id,toggle.id);
  assert.equal(fresh.box.children[0].textContent,"Diagram");
  assert.equal(fresh.hidden,false);
  const copy=node("pre","first");
  await drawDiagram(copy);
  assert.equal(copy.hidden,false);
  assert.notEqual(copy.box.children[0].id,toggle.id);
  fresh.box.children[0].onclick();
  assert.equal(fresh.box.children[0].textContent,"Source");
  assert.equal(fresh.hidden,true);
  await redraw;
  assert.equal(sent.length,1);

  const broken=node("pre","broken"), failed=drawDiagram(broken);
  await tick();
  reply(frame.contentWindow,{id:sent.at(-1).id,svg:"x".repeat(1024*1024),width:50});
  await failed;
  const hanging=node("pre","hanging"), timedOut=drawDiagram(hanging);
  await tick();
  const left=node("pre","left behind"), skipped=drawDiagram(left);
  sources.splice(sources.indexOf(left),1);
  assert.equal(alarm.ms,5000);
  alarm.run();
  await Promise.all([timedOut,skipped]);
  assert.equal(sent.some(item=>item.source==="left behind"),false);
  for (const source of [broken,hanging]) {
    assert.equal(source.hidden,false);
    assert.equal(source.box.children.at(-1).textContent,"This diagram could not be drawn.");
    const reopened=node("pre",source.textContent);
    await drawDiagram(reopened);
    assert.equal(reopened.box.children.at(-1).textContent,"This diagram could not be drawn.");
  }
  assert.equal(frame.removed,true);
  routeReady=false;
  const waiting=node("pre","next");
  await drawDiagram(waiting);
  assert.equal(waiting.box.children[0].textContent,"Loading…");
  sources.splice(sources.indexOf(waiting),1);
  routeReady=true;
  const next=node("pre","next"), recovered=drawDiagram(next);
  await tick();
  frames[1].onload();
  await tick();
  reply(frames[1].contentWindow,{...picture,id:sent.at(-1).id});
  await recovered;
  assert.equal(next.box.children[0].textContent,"Source");

  const fs=require("node:fs"), vm=require("node:vm");
  const sandbox=vm.createContext({structuredClone,window:{addEventListener(){}},
    DIAGRAM_COLORS:{text:"#ddd",background:"#080C16",hover:"#0F1C2B",quiet:"#6E7F93",frame:"#24364B"}});
  for (const path of process.argv.slice(2)) vm.runInContext(fs.readFileSync(path,"utf8"),sandbox);
  const directive={htmlLabels:true,dompurifyConfig:{},altFontFamily:"serif",wrap:true};
  await sandbox.mermaid.parse("%%{init: "+JSON.stringify(directive)+"}%%\nflowchart LR\nA-->B");
  const {getConfig,getSiteConfig}=sandbox.mermaid.mermaidAPI;
  for (const option of Object.keys(directive)) assert.deepEqual(getConfig()[option],getSiteConfig()[option],option);
  console.log("passed");
})().catch(error => {console.error(error); process.exitCode=1;});
"""
    script = tmp_path / "diagrams.js"
    source = PAGE[PAGE.index("const diagrams =") : PAGE.index("function formattedText")]
    script.write_text(doubles + source + checks, encoding="utf-8")
    host = Path("plugins/legion/src/legion/host")
    result = subprocess.run([NODE, str(script), str(host / "mermaid.min.js"), str(host / "mermaid-frame.js")], capture_output=True, text=True, encoding="utf-8", timeout=30, check=False)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "passed"


def test_browser_uses_the_terminal_warning_colour() -> None:
    assert f"--low:{COLORS['low']};" in PAGE


def test_hover_looks_stand_only_where_a_pointer_hovers() -> None:
    # A phone keeps :hover on the row after a tap, so every hover look belongs in the hover rule.
    style = re.sub(r"/\*.*?\*/", "", PAGE.split("<style", 1)[1].split("</style>", 1)[0], flags=re.DOTALL)
    opened_blocks: list[str] = []
    outside, inside = [], []
    for text, brace in re.findall(r"([^{}]*)([{}])", style):
        if brace == "}":
            opened_blocks.pop()
            continue
        selector = text.rsplit(";", 1)[-1].strip()
        if ":hover" in selector and not selector.startswith("@"):
            (inside if "@media (hover:hover)" in opened_blocks else outside).append(selector)
        opened_blocks.append(selector)
    assert inside
    assert outside == []


@pytest.mark.integration
def test_sidebar_clamps_and_switches_at_700_pixels(tmp_path: Path) -> None:
    result = opened(tmp_path, sidebar=True)
    assert result["widths"][:2] == [[240, False], [250, False]]
    assert result["widths"][2] == [480, False]
    assert 130 <= result["widths"][3][0] <= 450
    assert result["widths"][4][1] is True
    assert result["widths"][5:] == [[240, False], [130, False]]
    assert result["splitterFocused"]


@pytest.mark.integration
def test_page_list_width_is_kept_on_reload(tmp_path: Path) -> None:
    resized = opened(tmp_path, sidebar=True)
    reloaded = opened(tmp_path, local=resized["local"])
    assert reloaded["navWidth"] == resized["widths"][-1][0]


@pytest.mark.integration
def test_the_marked_page_is_brought_into_view_on_narrow_windows(tmp_path: Path) -> None:
    place = drawn_home(tmp_path)
    reading = browser_read(place)
    key = next(project["id"] for project in reading["data"]["projects"] if project["name"] == "shop")
    selection = f"project:{key}"
    result = opened(
        tmp_path,
        stored=json.dumps({"key": "k", "selection": "all", "by": "project"}),
        answer=reading,
        viewport=390,
        click=(f"card:{selection}", f"open:{selection}"),
        findSteps=[("refresh", browser_read(place, key)), ("open", "menu")],
    )
    assert result["navScrolls"] == [[selection + "/overview", {"block": "nearest", "inline": "nearest"}]]


@pytest.mark.integration
def test_phone_menu_starts_from_the_page_each_time(tmp_path: Path) -> None:
    place = drawn_home(tmp_path)
    key = repo_key(tmp_path / "shop")
    shop = f"project:{key}"
    selection = shop + "/goals"
    result = opened(
        tmp_path,
        stored=json.dumps({"key": "k", "selection": selection}),
        answer=browser_read(place, key + "/goals"),
        viewport=390,
        findSteps=[("open", "menu"), ("open", "guardian:river"), ("open", "guardian:river"), ("open", "menu"), ("open", "menu")],
    )["findResults"]
    assert [step["expandedOwners"] for step in result] == [[shop], ["guardian:river"], [], [], [shop]]
    assert [step["phoneTitle"] for step in result] == ["Menu", "Menu", "Menu", "Goals", "Menu"]
    assert result[3]["phoneOwner"] == "shop"
    assert all(step["selection"] == selection for step in result)


@pytest.mark.integration
def test_desktop_menu_opens_one_owner_without_leaving_the_page(tmp_path: Path) -> None:
    place = drawn_home(tmp_path)
    key = repo_key(tmp_path / "shop")
    shop, river = f"project:{key}", "guardian:river"
    selection = shop + "/goals"
    result = opened(
        tmp_path,
        stored=json.dumps({"key": "k", "selection": selection, "by": "project"}),
        answer=token_read(place, f"{key}/goals"),
        outside=True,
        findSteps=[("open", river), ("open", river), ("open", shop), ("open", shop + "/overview")],
    )
    steps = result["findResults"]
    assert [step["expandedOwners"] for step in steps] == [[river], [], [shop], [shop]]
    assert [step["selection"] for step in steps] == [selection, selection, selection, shop]
    assert [step["requests"] for step in steps[:3]] == [0, 0, 0]
    assert result["signedInMenu"]


@pytest.mark.integration
@pytest.mark.parametrize(("page", "title", "back"), [("", "Goal", "menu"), ("/goals", "Goals", "back")])
def test_phone_detail_bar_and_back_keep_the_list_position(tmp_path: Path, page: str, title: str, back: str) -> None:
    place = drawn_home(tmp_path)
    key = repo_key(tmp_path / "shop")
    result = opened(
        tmp_path,
        stored=json.dumps({"key": "k", "selection": f"project:{key}{page}"}),
        answer=browser_read(place, key + page),
        viewport=390,
        findSteps=[("scroll-main", 175), ("open", f"goal:{GOAL}"), ("settle-history", ""), ("open" if back == "menu" else back, "menu")],
    )["findResults"]
    assert result[2]["phoneTitle"] == title
    assert result[2]["phoneOwner"] == "shop"
    assert result[3]["phoneTitle"] == ("Goals" if page else "Overview")
    assert result[3]["opened"] is None
    assert result[3]["mainScroll"] == 175


@pytest.mark.integration
def test_phone_overview_goal_has_its_timeline_without_a_second_goals_button(tmp_path: Path) -> None:
    place = drawn_home(tmp_path)
    key = repo_key(tmp_path / "shop")
    shop = f"project:{key}"
    goal = f"goal:{GOAL}"
    result = opened(
        tmp_path,
        stored=json.dumps({"key": "k", "selection": shop}),
        answer=browser_read(place, key),
        viewport=390,
        findSteps=[
            ("open", goal),
            ("refresh", browser_read(place, f"{key}/goals/{goal}")),
        ],
    )
    assert result["findResults"][-1]["phoneTitle"] == "Goal"
    assert "Milestones" in result["texts"]
    assert "View in Goals" not in result["texts"]


@pytest.mark.integration
def test_phone_overview_milestone_with_a_parent_goal_opens_goals_and_returns(tmp_path: Path) -> None:
    place = drawn_home(tmp_path)
    key = repo_key(tmp_path / "shop")
    milestone = f"milestone:{GOAL}/{MILESTONE}"
    folder = tmp_path / "shop" / ".legion/state/goals" / GOAL / "milestones" / MILESTONE
    write_tasks(folder, GOAL, MILESTONE, [("1", "Check payment", "active", None)])
    overview = browser_read(place, key)
    opened_milestone = browser_read(place, f"{key}/goals/{milestone}")

    result = opened(
        tmp_path,
        stored=json.dumps({"key": "k", "selection": f"project:{key}"}),
        answer=overview,
        viewport=390,
        findSteps=[
            ("scroll-main", 175),
            ("open", milestone),
            ("refresh", opened_milestone),
            ("open", "menu"),
            ("refresh", overview),
        ],
    )
    steps = result["findResults"]
    assert steps[2]["selection"] == f"project:{key}/goals"
    assert (steps[2]["phoneTitle"], steps[2]["preview"]) == ("Milestone", "Payment")
    assert (steps[-1]["phoneTitle"], steps[-1]["mainScroll"]) == ("Overview", 175)


@pytest.mark.integration
def test_guardian_needs_heading_counts_requests_and_inbox_lists_letters(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    place.guardian("River")
    shop = place.project("shop")
    chat = place.chat("river", "Receipts", shop)
    place.handoff(chat.id, "- shop: Approve the receipt")
    place.letter(shop, "Please check the receipt.")
    place.letters[0] = place.letters[0].model_copy(update={"taken_guardian": "river"})
    selection = "guardian:river"
    result = opened(tmp_path, stored=json.dumps({"key": "k", "selection": selection}), answer=browser_read(place, selection))
    assert result["needsHeading"] == [[None, "1"]]
    assert "Inbox" in result["texts"]
    assert "Please check the receipt." in result["texts"]


@pytest.mark.integration
def test_sidebar_badges_count_running_work_and_current_requests(tmp_path: Path) -> None:
    place = drawn_home(tmp_path)
    result = opened(tmp_path, stored=KEPT, answer=browser_read(place))
    assert ["guardian:river", "2", "running"] in result["badges"]
    assert ["guardian:river", "◆ 1", "owner"] in result["badges"]
    assert "ask" in result["classes"]
    reading = browser_read(DashboardHome(tmp_path / "empty"))
    empty = opened(tmp_path, stored=KEPT, answer=reading)
    assert "Nothing needs you" in empty["texts"]
    assert "ask" not in empty["classes"]


@pytest.mark.integration
def test_a_reloaded_tab_reads_again_with_its_own_key_and_choice(tmp_path: Path) -> None:
    result = opened(tmp_path, stored=KEPT)
    assert ["/dashboard/view?place=shop", "Bearer old-key"] in result["requests"]
    assert json.loads(result["stored"][TAB]) == json.loads(KEPT)


@pytest.mark.integration
@pytest.mark.parametrize("change", ["task done", "new milestone"])
def test_open_in_work_milestone_keeps_its_details_on_refresh(tmp_path: Path, change: str) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop", "Spring shop", "Payment")
    folder = shop / f".legion/state/goals/{GOAL}/milestones/{MILESTONE}"
    write_tasks(folder, GOAL, MILESTONE, [("1", "Refund form", "active", None)])
    key = repo_key(shop)
    before = browser_read(place, key)
    if change == "task done":
        write_tasks(folder, GOAL, MILESTONE, [("1", "Refund form", "done", None)])
    else:
        other = "20260501-100200-b002"
        write_json(folder.parent / other / "milestone.json", item(other, "Shipping", "active", goalId=GOAL))
        write_json(folder / "milestone.json", item(MILESTONE, "Payment", "waiting", goalId=GOAL, waitingOn="Review"))
    milestone = f"milestone:{GOAL}/{MILESTONE}"
    result = opened(
        tmp_path,
        stored=json.dumps({"key": "k", "selection": f"project:{key}"}),
        answer=before,
        findSteps=[("open", milestone), ("refresh", browser_read(place, key))],
    )
    assert result["findResults"][-1]["inlineOpen"] == [milestone]
    assert result["detailTitle"] is None
    assert ("Waiting for: Review" if change == "new milestone" else "done") in result["texts"]
    assert "Refund form" in result["texts"]


@pytest.mark.integration
@pytest.mark.parametrize(("amount", "mixed"), ROADMAP_DAMAGE_CASES, ids=["one", "several", "mixed"])
def test_the_browser_summarizes_damaged_roadmaps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, amount: int, mixed: bool) -> None:
    place = DashboardHome(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path))
    shop, files = damaged_roadmap(place, amount, mixed)
    key = repo_key(shop)
    stale = "goals/order.json: the order names 20260502-110000-0000, which is not an open item"
    history = "history/20260502-1100-goal-old.md: not a history header"
    summary = "shop · The roadmap has damaged files. Ask your Guardian."
    for address in ("", key, f"{key}/goals", f"{key}/backlog", f"{key}/artifacts", f"{key}/history"):
        selection = f"project:{address}" if address else "all"
        reading = browser_read(place, address)
        result = opened(tmp_path, stored=json.dumps({"key": "k", "by": "project", "selection": selection}), answer=reading)
        assert result["status"] == ""
        text = "\n".join(result["texts"])
        assert text.count(summary) == 1
        if address.endswith("/goals"):
            assert all(name in text for name in files if name.startswith("goals/"))
            continue
        assert all(name not in json.dumps(reading) for name in files)
        assert all(f"the order names {Path(name).parent.name}" not in text for name in files if name.endswith("/goal.json"))
        assert stale not in text
        assert (history in text) is (mixed and address.endswith(("/artifacts", "/history")))


@pytest.mark.integration
@pytest.mark.parametrize("page", ["goals", "backlog"])
def test_project_pages_list_every_item_and_survive_a_reload(tmp_path: Path, page: str) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop", "Spring shop", "Payment")
    names = ["Spring shop"]
    goal_ids = [f"20260501-110000-{number:04x}" for number in range(1, 11)]
    for number, other in enumerate(goal_ids, 1):
        title = f"Shop goal {number:02}"
        write_json(shop / f".legion/state/goals/{other}/goal.json", item(other, title, "planned"))
        names.append(title)
    if page == "backlog":
        names = []
        for number in range(44):
            identifier = f"20260501-100200-{number:04x}"
            name = f"Idea {number:02}"
            names.append(name)
            write_json(shop / f".legion/state/backlog/{identifier}.json", item(identifier, name, "open", origin="owner", reason="The whole reason."))
    address = f"{repo_key(shop)}/{page}"
    identity = f"project:{address}"
    reading = browser_read(place, address)
    click = (f"backlog:20260501-100200-{43:04x}",) if page == "backlog" else (f"goal:{goal_ids[-1]}",)
    detail = browser_read(place, f"{address}/{click[0].removeprefix('backlog:')}")
    result = opened(tmp_path, stored=json.dumps({"key": "k", "by": "project", "selection": identity}), answer=reading, click=click, detailAnswer=detail)
    assert result["status"] == ""
    assert json.loads(result["stored"][TAB])["selection"] == identity
    assert result["opened"] == click[0]
    assert result["preview"] == names[-1]
    assert all(name in result["texts"] for name in names)
    if page == "goals":
        assert "No milestones yet" in result["texts"]
    else:
        assert "The whole reason." in result["texts"]


def history_rows(reading: dict) -> list[dict]:
    return reading["display"]["history"]["rows"]


@pytest.mark.integration
def test_history_keeps_the_native_date_editor_during_typing_and_refresh(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop")
    archive_work(shop, "goal", GOAL)
    address = f"{repo_key(shop)}/history"
    reading = browser_read(place, address)
    reading["display"]["history"]["today"] = "2026-07-27"
    updated = browser_read(place, address)
    updated["display"]["history"]["today"] = "2026-07-28"
    steps = [
        ("open", "filter:custom"),
        ("date", ["date:0", "0002-07-19"]),
        ("date", ["date:0", "0020-07-19"]),
        ("refresh", updated),
        ("date", ["date:0", "0202-07-19"]),
        ("date", ["date:0", "2026-07-19"]),
        ("date", ["date:1", "2026-07-03"]),
    ]
    result = opened(tmp_path, stored=json.dumps({"key": "k", "selection": f"project:{address}"}), answer=reading, findSteps=steps)
    *typing, whole, reversed_range = result["findResults"][1:]
    assert all(step["dateEditing"] == [[True, True]] for step in [*typing, whole])
    assert typing[2]["dates"] == ["0020-07-19", "2026-07-27"]
    assert all(step["days"] == [] for step in typing)
    assert len(whole["days"]) == 1
    assert reversed_range["dates"] == ["2026-07-19", "2026-07-03"]


@pytest.mark.integration
def test_history_takes_dates_in_either_order_and_a_link_opens_outside_the_week(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop")
    archive_work(shop, "goal", GOAL)
    folder = shop / ".legion/state/history"
    (folder / "goals-2020.md").write_text("| a | goal | Older work | - | 2020-01-03 | done | Shipped | - |\n", encoding="utf-8")
    address = f"{repo_key(shop)}/history"
    reading = browser_read(place, address)
    reading["display"]["history"]["today"] = "2026-07-27"
    [first, second] = history_rows(reading)
    first["tags"] = second["tags"] = ["all"]
    entry = first
    stored = json.dumps({"key": "k", "selection": f"project:{address}"})
    result = opened(
        tmp_path,
        stored=stored,
        answer=reading,
        findSteps=[("open", "filter:custom"), ("date", ["date:0", first["day"]]), ("date", ["date:1", second["day"]])],
    )
    empty, _, picked = result["findResults"]
    assert empty["days"] == []
    assert "No matching items" in result["texts"]
    assert picked["dates"] == [first["day"], second["day"]]
    assert picked["days"] == [first["group_label"], second["group_label"]]
    assert all(step["requests"] == 0 for step in result["findResults"])

    detail = browser_read(place, entry["place"])
    history_rows(detail)[0]["tags"] = ["all"]
    direct = opened(tmp_path, hash="#place=" + entry["place"], stored=stored, answer=detail)
    assert direct["days"] == []
    assert direct["preview"] == "Shop work"
    assert direct["opened"] == entry["id"]

    filtered = opened(
        tmp_path,
        stored=stored,
        answer=reading,
        findSteps=[("open", "filter:all"), ("open", entry["id"]), ("open", "filter:custom")],
    )
    assert filtered["findResults"][-2]["opened"] == entry["id"]
    assert filtered["findResults"][-1]["opened"] is None


def chrome_page(tmp_path: Path, page: Path | str, size: str, **opening: str) -> str:
    chrome = shutil.which("chrome") or shutil.which("google-chrome") or shutil.which("chromium")
    if chrome is None:
        installed = Path(os.environ.get("PROGRAMFILES", "C:/Program Files")) / "Google/Chrome/Application/chrome.exe"
        if not installed.is_file():
            pytest.skip("Chrome is not installed")
        chrome = str(installed)
    assert NODE is not None, "Node is required to run the dashboard checks in Chrome"
    env = os.environ.copy()
    if os.name == "nt":
        home = tmp_path / "home"
        local, roaming = home / "AppData/Local", home / "AppData/Roaming"
        # Chrome resolves the Windows default profile location before enabling its DevTools pipe.
        local.mkdir(parents=True)
        roaming.mkdir()
        env.update(USERPROFILE=str(home), LOCALAPPDATA=str(local), APPDATA=str(roaming))
    found = subprocess.run(
        [
            NODE,
            str(Path(__file__).with_name("dashboard_chrome.mjs")),
            chrome,
            str(tmp_path / "chrome"),
            size,
            (page.as_uri() if isinstance(page, Path) else page) + "#" + urlencode({"code": "sample", **opening}),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=120,
        check=False,
    )
    assert found.returncode == 0, found.stderr[-1500:]
    return found.stdout.split("<body", 1)[1].split(">", 1)[0]


def letters_in_chrome(
    tmp_path: Path,
    check: str,
    width: int = 390,
    *,
    reading: dict | None = None,
    change: Callable[[bytes], httpx.Response] | None = None,
) -> str:
    home = DashboardHome(tmp_path)
    home.guardian("River")
    home.guardian("Stone")
    home.letter(home.project("shop"), "A long letter")
    fixture = reading or token_read(home)
    start = "A long letter\n\n" + "Start of the letter. " * 30
    letter_id = reading["display"]["letters"]["rows"][0]["id"].removeprefix("letter:") if reading else fixture["data"]["letters"][0]["id"]
    fixture_file = {"address": f"letters/{letter_id}/file", "name": "shop.pdf", "kind": "text", "icon": "txt", "sizeText": "12 B"}
    fixture["display"].setdefault(
        "letters",
        {
            "rows": [
                {"id": f"letter:{letter_id}", "title": "A long letter", "subtitle": "Stone → shop", "mark": "letter", "tags": ["all", "needs"], "state": "new", "revision": "0123456789abcdef"},
            ],
            "filters": [{"id": "all", "label": "All", "count": 1}, {"id": "needs", "label": "Needs you", "count": 1}],
        },
    )
    setup = (
        """
<script>
const fixture = READING;
const wholeText = WHOLE_LETTER;
const files = [FIXTURE_FILE];
let keep, finishKeep, keepPosts = 0;
let changeLetterReply;
localStorage.setItem("legion-dashboard-folds", JSON.stringify({"all|inbox":true}));
let refusedPath, finishDownload, downloadRequested = false;
let stallDownload = false;
const downloaded = [];
const fetchFile = window.fetch.bind(window);
HTMLAnchorElement.prototype.click = function () {
  downloaded.push({name:this.download, bytes:fetchFile(this.href).then(reply => reply.arrayBuffer())});
};
const timeout = AbortSignal.timeout.bind(AbortSignal), schedule = window.setTimeout.bind(window);
AbortSignal.timeout = ms => timeout(ms === 15000 ? 1000 : ms);
window.setTimeout = (run, ms, ...args) => schedule(run, ms === 15000 ? 1000 : ms, ...args);
window.fetch = async (path, options) => {
  if (refusedPath && path.startsWith(refusedPath)) return new Response(null, {status:401});
  if (path.includes("/file?")) {
    if (path.includes("download=true")) {
      downloadRequested = true;
      await new Promise(done => { finishDownload = done; });
      return fetchFile(stallDownload ? "/download-stall" : "/download-slow", options);
    }
    return Response.json({detail:"This file is not readable text."}, {status:415});
  }
  if (path.endsWith("/keep")) {
    if (JSON.parse(options.body).id !== fixture.data.letters[0].id) throw new Error("Wrong letter ID");
    if (options.signal) throw new Error("Saving a letter uses the regular request timeout");
    keepPosts++;
    await new Promise(done => { finishKeep = done; });
    keep.saved = true;
    return new Response(null, {status:204});
  }
  if (path.endsWith("/letter/change")) return changeLetterReply ? changeLetterReply(JSON.parse(options.body)) : fetchFile(path, options);
  return Response.json(path.includes("/letter?") ? {text:wholeText, files, keep:keep && {...keep}} :
    path.endsWith("/limits") ? {subscriptions:[]} : fixture);
};
</script>
""".replace("READING", json.dumps(fixture))
        .replace("WHOLE_LETTER", json.dumps(start + "\n\nWords further down the letter.\n" * 180))
        .replace("FIXTURE_FILE", json.dumps(fixture_file))
    )
    checks = """
<script>
{
const expect = (ok, words) => { if (!ok) throw new Error(words); };
const waitFor = async (ready, words = "The page did not reach the expected state") => {
  for (let n = 0; n < 3000 && !ready(); n++) await new Promise(done => setTimeout(done, 10));
  expect(ready(), words);
};
const signInAgain = async () => {
  $("#token").value = "sample";
  $("#signin form").requestSubmit();
  await waitFor(() => $("#signin").hidden && $("#view").classList.contains("overview"));
};
const openLetter = () => {
  const fold = $('[data-id="fold:inbox"]');
  if (fold) fold.parentElement.open = true;
  $(".letter-row button").click();
};
(async () => {
  try {
    await signInAgain();
    CHECK
    document.body.dataset.result = "passed";
  } catch (error) {
    document.body.dataset.result = error.message;
  }
})();
}
</script>
""".replace("CHECK", check)
    page = (PAGE.replace("{outside}", "true").replace("<script nonce=", setup + "<script nonce=", 1) + checks).encode()

    class LetterServer(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            if self.path != "/dashboard/letter/change" or change is None:
                self.send_error(404)
                return
            reply = change(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(reply.status_code)
            for name in ("Content-Type", "Legion-Letter-Revision"):
                if name in reply.headers:
                    self.send_header(name, reply.headers[name])
            self.end_headers()
            self.wfile.write(reply.content)

        def do_GET(self) -> None:
            if self.path not in ("/download-slow", "/download-stall"):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(page)
                return
            block = b"PDF fixture\n" * 1024
            self.send_response(200)
            self.send_header("Content-Disposition", "attachment; filename=shop.pdf")
            self.send_header("Content-Length", str(7 * len(block)))
            self.end_headers()
            with suppress(ConnectionError):
                for index in range(7):
                    if index:
                        time.sleep(1.5 if self.path == "/download-stall" else 0.25)  # wait-ok: pace the HTTP fixture
                    self.wfile.write(block)
                    self.wfile.flush()

        def log_message(self, format: str, *args: object) -> None:
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), LetterServer) as server:
        server_thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        server_thread.start()
        try:
            return chrome_page(tmp_path, f"http://127.0.0.1:{server.server_port}/", f"{width},844")
        finally:
            server.shutdown()
            server_thread.join()


@pytest.mark.integration
@pytest.mark.parametrize("action", ["sign out", "refresh", "open letter", "refresh with letter"])
def test_phone_returns_to_sign_in_in_chrome(tmp_path: Path, action: str) -> None:
    check = """
const action = ACTION;
if (action === "sign out") {
  $("#phone-control").click();
  $("#sign-out").click();
} else {
  if (action === "refresh with letter") { openLetter(); await waitFor(() => $(".letter-text")); }
  refusedPath = action === "open letter" ? "/dashboard/letter?" : "/dashboard/view";
  if (action === "open letter") openLetter();
  else await read();
}
await waitFor(() => !$("#signin").hidden && !$(".list-preview"));
expect(getComputedStyle($("#phone-bar")).display === "none", "The old dashboard bar is still visible");
expect($("#sign-error").textContent === (action === "sign out" ? "" : WRONG), "Wrong sign-in message");
expect($("#signin form").getBoundingClientRect().height > 0 && document.activeElement === $("#token"), "The sign-in form is hidden or unfocused");
refusedPath = undefined;
await signInAgain();
expect($("#signed-name").textContent === "My phone", "The device name was not restored");
""".replace("ACTION", json.dumps(action)).replace("WRONG", json.dumps(WRONG))
    assert 'data-result="passed"' in letters_in_chrome(tmp_path, check)


@pytest.mark.integration
@pytest.mark.parametrize("width", [1400, 390])
def test_letters_open_in_the_shared_preview_and_download_in_chrome(tmp_path: Path, width: int) -> None:
    check = """
const opener = $(".letter-row button");
openLetter();
await waitFor(() => $(".letter-text")?.textContent.includes("Words further down"));
const preview = $(".list-preview");
expect(preview.classList.contains("file-preview"), "The letter is outside the shared preview");
expect(preview.querySelector(".letter-text").compareDocumentPosition(preview.querySelector(".file-button")) & Node.DOCUMENT_POSITION_FOLLOWING, "Files preceded the text");
expect($(".list-filters").textContent === "All1Needs you1", "Unwanted filters");
expect(!$(".list-rows").textContent.includes("Only the newest"), "An uncut list showed the limit notice");
fixture.display.letters.cut = ["needs"];
preview.scrollTop = 400;
fixture.data.read_at = new Date(Date.parse(fixture.data.read_at) + 60000).toISOString();
await read();
expect($(".list-preview").scrollTop === 400, "Refresh moved the reading place");
expect($(".list-rows").textContent.includes("Only the newest 100 are shown."), "A cut list hid the limit notice");
$(".file-button").click();
await waitFor(() => $(".file-download"));
expect($(".file-content").textContent === "This file is not readable text.Download", "Download must follow the file problem");
const download = $(".file-download");
download.click();
expect(download.disabled && download.textContent === "Downloading…", "Download gave no feedback");
await waitFor(() => downloadRequested);
if (!narrow()) {
  $(".list-larger").click();
  expect(document.body.classList.contains("large-view"), "Large view did not open");
  leaveLarge();
} else {
  $("#phone-control").click();
  expect($(".letter-text").textContent.includes("Words further down"), "Back did not return to the letter");
}
history.back();
await waitFor(() => !$(".list-preview") && $(".letter-row button"));
expect(document.activeElement.dataset.id === opener.dataset.id, "Back lost the Inbox row");
finishDownload();
await waitFor(() => downloaded.length || !download.disabled);
expect(downloaded[0]?.name === "shop.pdf", "The slow download stopped while bytes were still arriving");
expect((await downloaded[0].bytes).byteLength === 7 * 1024 * 12, "The slow download lost bytes");

openLetter();
await waitFor(() => $(".file-button"));
$(".file-button").click();
await waitFor(() => $(".file-download"));
const stalled = $(".file-download");
stallDownload = true;
finishDownload = null;
stalled.click();
await waitFor(() => finishDownload);
finishDownload();
await waitFor(() => !stalled.disabled);
expect(downloaded.length === 1 && $("#notice").textContent.includes("The download timed out. Try again."), "A stalled download did not report the timeout");
const rows = fixture.display.letters.rows;
fixture.display.letters = {read_failed:true};
await read();
expect($(".letter-text"), "A read failure closed the letter");
fixture.display.letters = {rows:[...rows].slice(1)};
fixture.data.letters = [];
await read();
expect(!$(".list-preview") && $("#notice").textContent.includes("A long letter"), "A gone letter did not close with its title");
"""
    assert 'data-result="passed"' in letters_in_chrome(tmp_path, check, width)


@pytest.mark.integration
def test_a_letter_opens_both_files_with_the_same_path(tmp_path: Path) -> None:
    check = """
const address = files[0].address;
files[0].name = "plans/note.txt";
files.push({...files[0], address:address + "-second"});
openLetter();
await waitFor(() => $(".folder"));
$(".folder").click();
const rows = [...document.querySelectorAll(".list-preview .file-button:not(.folder)")];
expect(rows.length === 2, "The folder lost an attachment with the same path");
for (const [index, row] of rows.entries()) {
  const id = "detail:file:" + address + (index ? "-second" : "");
  expect(row.dataset.id === id, "The file row points to the wrong attachment");
  document.querySelector(`[data-id="${id}"]`).click();
  await waitFor(() => $(".file-download"));
  expect(document.querySelector(`[data-id="${id}"]`).getAttribute("aria-pressed") === "true", "The file did not open");
}
"""
    assert 'data-result="passed"' in letters_in_chrome(tmp_path, check, width=1400)


@pytest.mark.integration
@pytest.mark.parametrize("width", [1400, 390])
def test_letter_save_row_in_chrome(tmp_path: Path, width: int) -> None:
    check = """
keep = {address:"guardian:river/artifacts/20270101-000000-1234", where:"with River", saved:false};
openLetter();
await waitFor(() => $(".file-button"), "The letter did not open");
expect(!$(".save-row"), "A read token has a save row");
fixture.token.right = "read and answer";
await read();
await waitFor(() => $(".save-row"), "The answer right did not reveal Save");
const save = $(".save-row");
expect(save.querySelector("b").textContent === "Save as artifact", "Wrong save label");
expect(save.querySelector("small").textContent === "Stays with River when this letter goes away.", "Wrong home");
expect(save.closest(".letter-acts") && $(".file-button").compareDocumentPosition(save) & Node.DOCUMENT_POSITION_FOLLOWING, "Save precedes the files");
expect(save.getBoundingClientRect().height >= 44, "Save target is too small");
$(".file-button").click();
await waitFor(() => $(".file-download"), "The attachment did not open");
if (narrow()) {
  expect(!$(".save-row"), "Save appears in a phone file");
  $("#phone-control").click();
} else {
  $(".list-larger").click();
  expect(!$(".save-row").getBoundingClientRect().height, "Save appears in Large view");
  leaveLarge();
}
$(".save-row").click();
await waitFor(() => finishKeep && $(".save-row").disabled, "Save did not stay pressed while copying");
expect(getComputedStyle($(".save-row")).opacity !== "1", "The pressed row looks idle");
$(".save-row").click();
finishKeep();
await waitFor(() => $(".save-row b")?.textContent === "Open the artifact", "Saving did not reveal Open");
expect($(".save-row small").textContent === "Saved with River.", "Wrong saved state");
keep.saved = false;
await read();
await waitFor(() => $(".save-row b")?.textContent === "Save as artifact", "Deleting the artifact did not restore Save");
$(".save-row").click();
await waitFor(() => keepPosts === 2);
finishKeep();
await waitFor(() => $(".save-row b")?.textContent === "Open the artifact", "Saving again did not reveal Open");
fixture.display.artifacts = {owner:"guardian:river", rows:[{id:"pack:" + keep.address, title:"A long letter", address:keep.address, tags:["all"], files:[]}],
  filters:[{id:"all", label:"All", count:1}]};
fixture.token.right = "read";
await read();
expect($(".save-row b")?.textContent === "Open the artifact", "A read token cannot see the saved copy");
$(".save-row").click();
await waitFor(() => $(".list-preview h2")?.textContent === "A long letter" && !$(".save-row"), "Open did not show the artifact");
expect(selection === "guardian:river/artifacts", "The link opened the wrong shelf");
expect(keepPosts === 2, "Opening the artifact wrote again");
$(narrow() ? "#phone-control" : '[data-id="close-preview"]').click();
await waitFor(() => $(".save-row b")?.textContent === "Open the artifact", "Closing did not return to the letter");
keep.saved = false;
await read();
await waitFor(() => !$(".save-row"), "A read token still has a row after the artifact was removed");
"""
    assert 'data-result="passed"' in letters_in_chrome(tmp_path, check, width)


@pytest.mark.integration
@pytest.mark.parametrize("width", [390, 1400])
def test_letter_actions_in_chrome(tmp_path: Path, width: int) -> None:
    check = """
const row = fixture.display.letters.rows[0];
Object.assign(row, {state:"taken", guardian:"river", takenBy:"River"});
fixture.token.right = "read and answer";
keep = {address:"guardian:river/artifacts/saved", where:"with River", saved:true};
const click = (id, detail = 0) => {
  const node = find(id);
  node.focus({preventScroll:true});
  node.dispatchEvent(new MouseEvent("click", {bubbles:true, detail}));
};
let sent = [], release;
changeLetterReply = async body => {
  sent.push(body);
  expect(body.id === fixture.data.letters[0].id, "Wrong letter");
  if (body.action === "delete") {
    expect(body.revision === "4444444444444444", "Delete used an old revision");
    fixture.display.letters.rows = [];
    fixture.data.letters = [];
    throw new TypeError("Reply lost after deletion");
  }
  if (body.action === "put_back") {
    expect(body.revision === "1111111111111111", "Put back used an old revision");
    Object.assign(row, {state:"new", takenBy:"", revision:"2222222222222222", tags:["all","work"]});
    return Response.json({detail:"Put back"}, {headers:{"Legion-Letter-Revision":row.revision}});
  }
  await new Promise(done => { release = done; });
  Object.assign(row, {state:"taken", takenBy:"Stone", revision:"1111111111111111", guardian:"stone", subtitle:"Stone → Stone"});
  return Response.json({detail:"Stone has taken this letter. Nothing was changed."}, {status:409, headers:{"Legion-Letter-Revision":row.revision}});
};
openLetter();
await waitFor(() => find("letter-delete"), "Delete did not appear for the answer token");
const color = node => getComputedStyle(node).color;
const danger = color(find("letter-delete"));
expect(color($(".act-delete svg")) === danger && danger !== color(find("letter-give")), "The Delete row and sign need their own danger colour");
const press = (x, y, pointerType = "mouse") => document.elementFromPoint(x, y)?.dispatchEvent(
  new PointerEvent("click", {bubbles:true, detail:1, clientX:x, clientY:y, pointerType})
);
const center = node => {
  const {top, bottom} = node.getBoundingClientRect();
  return (top + bottom) / 2;
};
const aim = (id, x, y) => {
  const preview = $(".list-preview"), node = find(id);
  preview.scrollTop += center(node) - y;
  expect(document.elementFromPoint(x, y)?.closest("button") === node, "The press missed " + id);
};
const padding = document.createElement("style");
padding.textContent = ".list-preview {padding-bottom: 180px !important}";
document.head.append(padding);
const openAt = (id, pointerType) => {
  const opener = find(id);
  opener.scrollIntoView({block:"end"});
  $(".list-preview").scrollTop += 32;
  const x = opener.getBoundingClientRect().left + 48, y = center(opener);
  expect(document.elementFromPoint(x, y)?.closest("button") === opener, "The press missed " + id);
  const openedAt = performance.now();
  press(x, y, pointerType);
  return {x, y, openedAt};
};
const ready = id => waitFor(() => find(id)?.getAttribute("aria-disabled") === null ||
  find(id)?.getAttribute("aria-disabled") === "false", id + " never became ready");
for (const [opener, choice, cancel] of [
  ["letter-delete", "letter-delete-final", "letter-keep-it"],
  ["letter-give", "letter-give:stone", "letter-give"],
]) {
  for (const [offset, pointerType] of [[26, "touch"], [0, "touch"], [26, "mouse"], [0, "mouse"]]) {
    const {x, y} = openAt(opener, pointerType);
    aim(choice, x, y + offset);
    press(x, y + offset, pointerType);
    expect(sent.length === 0 && $(".act-ask"), "A second press activated " + choice + " at offset " + offset);
    expect(find(choice).getAttribute("aria-disabled") === "true" && +getComputedStyle(find(choice)).opacity < 1,
      choice + " looked ready during the pause");
    click(cancel);
  }
  const focused = find(opener);
  let openedOnEnter = false;
  focused.addEventListener("click", () => { openedOnEnter = Boolean($(".act-ask")); }, {once:true});
  focused.focus({preventScroll:true});
  await new Promise(done => {
    window.finishDashboardEnter = done;
    pressDashboardEnter("");
  });
  expect(openedOnEnter, "Enter did not open " + opener);
  expect(sent.length === 0, "Enter twice activated " + choice);
  if (opener === "letter-delete") {
    expect(!$(".act-ask") && document.activeElement === find(opener), "Enter on Keep it did not return to Delete");
    click(opener);
  }
  expect(document.activeElement === find(opener === "letter-give" ? choice : "letter-keep-it"), "Keyboard focus moved away from " + opener);
  find("keep:" + row.id).focus();
  document.activeElement.dispatchEvent(new KeyboardEvent("keydown", {key:"Escape", bubbles:true}));
  expect(!$(".act-ask") && document.activeElement === find(opener), "Escape from the letter did not close " + opener);
}
click("letter-delete");
expect(document.activeElement === find("letter-keep-it"), "Delete did not focus Keep it");
expect(color($(".danger-ask > b")) === danger && color(find("letter-delete-final")) === danger &&
  getComputedStyle($(".danger-ask")).borderLeftColor === danger, "The confirmation is not red");
expect($(".danger-ask").textContent.includes("Deleting it does not stop River.") &&
  $(".danger-ask").textContent.includes("Its file goes too. The artifact stays."), "Delete did not explain what happens");
click("letter-delete-final", 2);
expect(sent.length === 0 && $(".danger-ask"), "The second click confirmed Delete");
find("letter-keep-it").dispatchEvent(new KeyboardEvent("keydown", {key:"Escape", bubbles:true}));
expect(!$(".danger-ask") && document.activeElement === find("letter-delete"), "Escape did not close Delete");

click("letter-delete");
row.revision = "aaaaaaaaaaaaaaaa";
navigate();
await waitFor(() => !$(".danger-ask") && find("letter-give"), "Changing the revision did not close the question");
expect(document.activeElement === find("letter-delete") && $(".letter-text"), "The new revision lost the letter or its focus");
const givePoint = openAt("letter-give", "mouse");
expect(!find("letter-give:river"), "Give offered its current Guardian");
await ready("letter-give:stone");
expect(performance.now() - givePoint.openedAt >= 1000, "Give became ready before a second elapsed");
expect(document.activeElement === find("letter-give:stone"), "Give moved focus when it became ready");
aim("letter-give:stone", givePoint.x, givePoint.y);
press(givePoint.x, givePoint.y);
await waitFor(() => release, "Give did not reach the service");
expect([...document.querySelectorAll(".letter-acts button")].every(button => button.disabled), "Rows stayed active during Give");
release();
await waitFor(() => $(".act-result")?.textContent.includes("Stone has taken") && find("letter-put-back"), "A stale Give did not show the new state");
expect(document.activeElement === find("letter-give"), "Give lost its focus");
const showRevision = async revision => {
  row.revision = revision;
  navigate();
  await waitFor(() => addresses[0]?.letterRevision === revision, "The letter did not show the new revision");
};
await showRevision("3333333333333333");
expect(!$(".act-result"), "A later revision kept the old refusal");
await showRevision("1111111111111111");
find("filter:needs").click();
click("letter-put-back");
await waitFor(() => $(".act-result")?.textContent === "Put back" && !find("letter-put-back") && find("letter-delete"), "Put back did not show the waiting letter");
expect(document.activeElement === find("letter-give") && $(".letter-text"), "Put back lost the letter or its focus");
expect(!find(row.id) && listFilter === "needs", "Put back did not preserve the filter after the letter moved");
await showRevision("4444444444444444");
expect(!$(".act-result"), "A later revision kept the old result");

fixture.token.right = "read";
navigate();
await waitFor(() => $(".letter-foot")?.textContent.includes("This token may only read."), "The read token did not get its note");
expect(!find("letter-delete") && $(".save-row.kept"), "Read access should only offer the saved artifact");
fixture.token.right = "read and answer";
navigate();
await waitFor(() => find("letter-delete"), "The restored answer right did not bring back Delete");
const deletePoint = openAt("letter-delete", "touch");
await ready("letter-delete-final");
expect(performance.now() - deletePoint.openedAt >= 1000, "Delete became ready before a second elapsed");
aim("letter-delete-final", deletePoint.x, deletePoint.y);
press(deletePoint.x, deletePoint.y, "touch");
await waitFor(() => !$(".list-preview") && $("#notice").textContent.includes("Legion does not know yet whether this was done."), "The vanished letter and lost reply were not shown");
expect(selection === "all" && sent.length === 3, "The lost reply did not return to All work after rereading");
"""
    assert 'data-result="passed"' in letters_in_chrome(tmp_path, check, width)


@pytest.mark.integration
def test_chrome_cannot_delete_a_letter_taken_since_it_opened(tmp_path: Path) -> None:
    home = DashboardHome(tmp_path)
    home.guardian("River")
    project = home.project("shop")
    session = home.chat("river", "Working", project)
    reader = Reader("river", session.id, session.conversations[0].id)
    stores = home.stores
    state = ServiceState(port=9090, health=Health(pid=42, started_at=datetime.now(UTC), version="1.2.3"), key=SecretStr("a" * 64))
    with (
        open_test_post(home.home, session_exists=stores.sessions.session_exists) as post,
        open_test_app(state, lambda: None, stores, post, safe=MissingSafe()) as app,
        TestClient(app, base_url=f"http://{state.address}") as client,
    ):
        with post.letters.upload(reader, Mailbox(guardian="river", repository=project), "letter", Manifest(text="A long letter")) as upload:
            pass
        identifier = upload.letter_id
        assert identifier
        outside = "device.example:8443"
        token = TokenStore(home.home).create("Phone", "read and answer")
        headers = {"Host": outside, "Origin": f"https://{outside}", "Authorization": f"Bearer {token.text}"}
        view = client.get("/dashboard/view", params={"place": "letters"}, headers={name: headers[name] for name in ("Host", "Authorization")})
        assert view.status_code == 200, view.text
        reading = view.json()
        [row] = reading["display"]["letters"]["rows"]
        assert row["state"] == "new"
        post.letters.take(reader, identifier)

        def change(body: bytes) -> httpx.Response:
            return client.post("/dashboard/letter/change", content=body, headers=headers | {"Content-Type": "application/json"})

        check = """
choose("letters");
const id = fixture.display.letters.rows[0].id;
await waitFor(() => find(id), "The Letters list did not appear");
find(id).click();
await waitFor(() => find("letter-delete"), "Delete did not appear");
find("letter-delete").click();
await waitFor(() => find("letter-delete-final")?.getAttribute("aria-disabled") !== "true", "Delete did not become ready");
find("letter-delete-final").click();
await waitFor(() => $(".act-result") || !$(".list-preview"), "No reply appeared");
expect($(".act-result")?.textContent === "River has taken this letter. Nothing was changed.",
  "The service accepted Delete from a stale Letters preview");
"""
        assert 'data-result="passed"' in letters_in_chrome(tmp_path / "browser", check, reading=reading, change=change)
        assert post.inbox.letter(identifier).envelope.state == "taken"


@pytest.mark.integration
def test_subscription_box_in_chrome(tmp_path: Path) -> None:
    reading = browser_read(DashboardHome(tmp_path))
    fixture = r"""
<script>
const subscription = {
  name:"desk", heading:"Codex Business", key:"codex:pool:desk", color:"#5B8DEF",
  accounts:[{name:"desk",kind:"local"}, ...Array.from({length:12}, (_, i) => ({name:"very-long-container-account-name-" + i,kind:"container"}))],
  windows:[{label:"Week",percent:60,text:"60%"}]
};
const unknown = {name:"cloud",heading:"Copilot",key:"copilot:cloud",accounts:[{name:"cloud",kind:"remote"}],
                 windows:[],status:"unknown",reason:"worker unreachable"};
window.fetch = async path => new Response(JSON.stringify(
  path.endsWith("/key") ? {key:"sample"} : path.endsWith("/limits") ?
    {subscriptions:[subscription,unknown]} : READING));
</script>
""".replace("READING", json.dumps(reading))
    checks = r"""
<script>
{
const box = () => document.querySelector(".limit-cell .ab");
const expanded = () => document.querySelector(".limits .ab[aria-expanded=true]");
const verify = (ok, message) => { if (!ok) throw new Error(message); };
const changed = check => new Promise(resolve => {
  if (check()) { resolve(); return; }
  const observer = new MutationObserver(() => {
    if (check()) { observer.disconnect(); resolve(); }
  });
  observer.observe(document.querySelector("main"), {childList:true,subtree:true});
});
(async () => {
  try {
    await changed(box);
    verify(box().textContent.includes("and 12 more"), "missing count");
    verify(document.querySelector(".limit-cell:last-child").textContent.includes("worker unreachable"), "missing reason");
    const next = () => document.querySelector(".limit-cell:last-child");
    const top = next().getBoundingClientRect().top;
    box().click();
    verify(expanded() === box() && box() === document.activeElement, "expanded subscription is not the focused box");
    verify(document.querySelectorAll(".limit-cell:first-child .ab").length === 1, "duplicate subscription button");
    verify(next().getBoundingClientRect().top === top, "neighbour moved");
    const list = expanded().querySelector(".accs");
    verify(list.scrollHeight > list.clientHeight, "long list does not scroll");
    const kind = list.querySelector("em.container");
    verify(kind.getBoundingClientRect().height === parseFloat(getComputedStyle(kind).lineHeight), "kind wraps");
    list.scrollTop = 46;
    const before = expanded();
    await changed(() => expanded() !== before);
    verify(expanded() && expanded() === document.activeElement, "refresh lost the open box or focus");
    verify(expanded().querySelector(".accs").scrollTop === 46, "refresh lost the list scroll");
    box().click();
    verify(!expanded() && box() === document.activeElement, "second click did not close and refocus");
    box().click();
    document.querySelector("main h1").click();
    verify(expanded() === box(), "outside click closed the box");
    verify(!document.querySelector(".limits h2 button"), "Limits heading opens a separate page");
    next().querySelector("button").click();
    verify(expanded() === next().querySelector("button") && !box().matches("[aria-expanded=true]"), "another box did not close the first");
    document.body.dataset.result = "passed";
  } catch (error) {
    document.body.dataset.result = error.message;
  }
})();
}
</script>
"""
    page = tmp_path / "limits.html"
    shell = PAGE.replace("const limitsInterval = 300000", "const limitsInterval = 100")
    page.write_text(shell.replace('<script nonce="{nonce}">', fixture + '<script nonce="{nonce}">') + checks, "utf-8")
    body = chrome_page(tmp_path, page, "1100,850")
    assert 'data-result="passed"' in body, body


def desktop_overview_in_chrome(tmp_path: Path, reading: dict, check: str) -> str:
    setup = """
<script>
const fixture = READING;
window.fetch = async path => Response.json(path.endsWith("/key") ? {key:"sample"} : path.endsWith("/limits") ? {subscriptions:[]} : fixture);
</script>
""".replace("READING", json.dumps(reading))
    checks = """
<script>
{
const expect = (ok, words) => { if (!ok) throw new Error(words); };
(async () => {
  try {
    for (let n = 0; n < 3000 && !$(".overview .opens"); n++) await new Promise(done => setTimeout(done, 10));
    CHECK
    document.body.dataset.result = "passed";
  } catch (error) {
    document.body.dataset.result = error.message;
  }
})();
}
</script>
""".replace("CHECK", check)
    page = tmp_path / "overview.html"
    page.write_text(PAGE.replace('<script nonce="{nonce}">', setup + '<script nonce="{nonce}">') + checks, "utf-8")
    return chrome_page(tmp_path, page, "1400,700")


@pytest.mark.integration
def test_desktop_story_text_stays_visible_under_a_hover_and_press(tmp_path: Path) -> None:
    home = DashboardHome(tmp_path)
    home.guardian("River")
    launch = home.launch("river", "Payment page", home.project("shop"))
    publish_launch(home.home, replace(launch, story="First line.\nSecond line.", story_at=time.time()))
    check = """
$(".now-title[aria-expanded=false]")?.click();
const toggle = $(".story-toggle"), row = toggle.parentElement, first = row.querySelector(".story-first");
first.scrollIntoView({block:"center"});
const {left, top, height} = first.getBoundingClientRect();
const colors = () => [getComputedStyle(toggle).backgroundColor, getComputedStyle(row).backgroundColor].join(" / ");
let hover;
toggle.addEventListener("mousemove", () => { hover = colors(); }, {once:true});
const pressed = new Promise(done => toggle.addEventListener("mousedown", () => requestAnimationFrame(done), {once:true}));
pressDashboardRow(JSON.stringify({x:left + 4, y:top + height / 2}));
await pressed;
const highlight = "rgba(0, 0, 0, 0) / rgb(19, 33, 50)";
expect(hover === highlight && colors() === highlight, `Hover ${hover}, press ${colors()} (button / row)`);
"""
    body = desktop_overview_in_chrome(tmp_path, browser_read(home), check)
    assert 'data-result="passed"' in body, body


@pytest.mark.integration
def test_desktop_story_stays_open_when_its_text_is_pressed(tmp_path: Path) -> None:
    home = DashboardHome(tmp_path)
    home.guardian("River")
    launch = home.launch("river", "Payment page", home.project("shop"))
    publish_launch(home.home, replace(launch, story="First line.\nSecond line.", story_at=time.time()))
    check = """
$(".now-title[aria-expanded=false]")?.click();
$(".story-toggle").click();
$(".window-story .story-paragraph").click();
expect($(".story-toggle").getAttribute("aria-expanded") === "true", "A press on the text closed the story");
"""
    body = desktop_overview_in_chrome(tmp_path, browser_read(home), check)
    assert 'data-result="passed"' in body, body


@pytest.mark.integration
def test_desktop_refresh_keeps_the_opened_task_in_place(tmp_path: Path) -> None:
    home = DashboardHome(tmp_path)
    home.guardian("River")
    shop = home.project("shop")
    asked = home.chat("river", "Receipts", shop)
    home.handoff(asked.id, "- shop: Approve the receipt")
    for index in range(20):
        home.run(f"receipt-{index}", "river", shop, f"Check receipt {index}")
    home.letter(shop, "Please check the receipt.")
    check = """
$(".run-inline button").click();
$("main").scrollTop = 200;
const opened = () => $(".run-inline [aria-expanded=true]").getBoundingClientRect().top;
const top = opened();
fixture.data.needs.push({...fixture.data.needs[0], id:"later", text:"Approve the refund"});
fixture.data.letters.push({...fixture.data.letters[0], id:"later", first_line:"A second letter"});
await read();
expect($(".ask").textContent.includes("Approve the refund"), "The refresh did not show the new request");
expect(Math.abs(opened() - top) < 1, "The opened task moved by " + (opened() - top));
"""
    body = desktop_overview_in_chrome(tmp_path, browser_read(home), check)
    assert 'data-result="passed"' in body, body


@pytest.mark.integration
def test_phone_list_filters_and_file_rows_in_chrome(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop")
    pack = artifact(shop, pinned=True, tags=["payment", "research"])
    for index in range(4):
        artifact(shop, identifier=f"20260502-100000-a00{index}", tags=[f"tag-{index}-{n}" for n in range(4)])
    for name in ("x" * 130 + ".md", "notes.txt", "data.json", "data.yml", "page.htm", "site.css", "site.js", "photo.svg", "sound.ogg", "video.mp4", "unknown"):
        (pack / name).write_text("File body", encoding="utf-8")
    shelf = repo_key(shop) + "/artifacts"
    fixture = """
<script>
const fixtureReading = READING;
window.fetch = async path => new Response(JSON.stringify(path.includes("/file?") ? {parts:["p File body"]} :
  path.endsWith("/key") ? {key:"sample"} : path.endsWith("/limits") ? {subscriptions:[]} : fixtureReading));
const verify = (ok, message) => { if (!ok) throw new Error(message); };
</script>
""".replace("READING", json.dumps(browser_read(place, shelf)))
    checks = """
<script>
{
const view = document.querySelector("#view");
const observer = new MutationObserver(async () => {
  if (!view.querySelector(".pack-open")) return;
  observer.disconnect();
  try {
    const filters = view.querySelector(".list-filters");
    verify(filters.querySelector(".pack-tags"), "tags must follow filters in the same strip");
    filters.scrollLeft = 200;
    verify(filters.scrollLeft === 200, "fixture strip does not scroll");
    fixtureReading.data.read_at = "2026-08-20T12:00:00Z";
    await read();
    verify(view.querySelector(".list-filters").scrollLeft === 200, "refresh moved the filter strip");
    view.querySelector(".pack-open").click();
    const preview = view.querySelector(".list-preview");
    const icons = [...preview.querySelectorAll(".file-kind")].map(node => node.classList[2]).sort();
    verify(icons.join() === "audio,css,html,image,js,json,md,txt,txt,video,yaml", "unexpected file signs: " + icons);
    const file = [...preview.querySelectorAll(".file-button")].find(node => node.textContent.startsWith("xxx"));
    verify(file.getBoundingClientRect().height >= 44 && file.scrollWidth <= file.clientWidth, "long file row overflows");
    file.click();
    const opened = view.querySelector(".list-preview");
    verify(opened.querySelector("h2").textContent.length > 130 && opened.scrollWidth === opened.clientWidth, "long file detail does not fit");
    verify(opened.querySelector(".file-buttons").getBoundingClientRect().height === 0, "file choices are visible in file detail");
    document.querySelector("#phone-control").click();
    verify(view.querySelector(".file-buttons").getBoundingClientRect().height > 0, "back did not restore the file choices");
    document.body.dataset.result = "passed";
  } catch (error) {
    document.body.dataset.result = error.message;
  }
});
observer.observe(view, {childList:true,subtree:true});
}
</script>
"""
    page = tmp_path / "files.html"
    shell = PAGE.replace("{outside}", "false").replace("<script nonce=", fixture + "<script nonce=", 1)
    page.write_text(shell + checks, "utf-8")
    body = chrome_page(tmp_path, page, "500,844", project=shelf)
    assert 'data-result="passed"' in body, body


@pytest.mark.integration
def test_desktop_file_opens_between_neighbours_and_keeps_its_place_in_chrome(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop")
    pack = artifact(shop, "A long artifact title that wraps above the files in its list")
    for index in range(24):
        (pack / f"{index:02}.txt").write_text("File body", encoding="utf-8")
    shelf = repo_key(shop) + "/artifacts"
    fixture = """
<script>
const fileReading = READING;
window.fetch = async path => path.includes("/file?") ? {ok:true, json:async () =>
  ({parts:Array.from({length:120}, (_, i) => ["p", null, "Line " + i + " with enough words to wrap ".repeat(7)])})} :
  Response.json(path.endsWith("/key") ? {key:"sample"} : path.endsWith("/limits") ? {subscriptions:[]} : fileReading);
</script>
""".replace("READING", json.dumps(browser_read(place, shelf)))
    checks = """
<script>
{
const view = document.querySelector("#view");
const check = (ok, message) => { if (!ok) throw Error(message); };
const observer = new MutationObserver(async () => {
  if (!view.querySelector(".pack-open")) return;
  observer.disconnect();
  try {
    view.querySelector(".pack-open").click();
    const preview = () => view.querySelector(".list-preview");
    const file = name => [...preview().querySelectorAll(".file-button")].find(row => row.textContent.startsWith(name));
    const heading = () => preview().querySelector("h2");
    const opened = () => preview().querySelector(".file-head");
    const content = () => preview().querySelector(".file-content");
    const large = () => preview().querySelector(".list-larger");
    const top = node => node.getBoundingClientRect().top;
    check(!large(), "Large view was offered before opening a file");
    file("15.txt").click();
    await new Promise(resolve => setTimeout(resolve, 0));
    check(opened()?.nextElementSibling === content(), "The opened text must follow its own row");
    check(content().nextElementSibling === file("16.txt"), "The next row must follow the opened text");
    heading().dispatchEvent(new MouseEvent("dblclick", {bubbles:true, detail:2}));
    check(!document.body.classList.contains("large-view"), "The heading opened Large view");
    check(top(opened()) < top(preview()) + preview().clientHeight / 2, "The opened row stayed too far down");
    preview().scrollTop += 450;
    check(Math.abs(top(opened()) - heading().getBoundingClientRect().bottom) <= 1, "The row did not stick below its wrapped heading");
    const original = content();
    fileReading.display.artifacts.rows[0].files.splice(16, 0, {...fileReading.display.artifacts.rows[0].files[16], name:"15a.txt", address:"new"});
    fileReading.data.read_at = "2026-08-20T12:00:00Z";
    await read();
    check(original === content() && opened().nextElementSibling === original, "A refresh moved or replaced the opened text");
    const reading = () => [...content().querySelectorAll("p")].find(p => p.getBoundingClientRect().bottom > opened().getBoundingClientRect().bottom + 1);
    const line = reading();
    check(line && line !== content().querySelector("p"), "The fixture never scrolled into the file");
    large().click();
    check(document.body.classList.contains("large-view") && !file("16.txt").getClientRects().length, "Large view showed another file row");
    check(preview().scrollWidth === preview().clientWidth && large().getBoundingClientRect().right > preview().clientWidth / 2,
      "Large view squeezed the file name against the edge");
    check(reading() === line, "Large view moved the reading line");
    document.dispatchEvent(new KeyboardEvent("keydown", {key:"Escape", bubbles:true}));
    check(!document.body.classList.contains("large-view") && reading() === line, "Escape lost the opened file or its reading line");
    const doubleFile = () => [1, 2].forEach(detail => file("15.txt").dispatchEvent(new MouseEvent("click", {bubbles:true, detail})));
    doubleFile();
    check(document.body.classList.contains("large-view") && reading() === line, "Double press did not open Large view");
    doubleFile();
    check(!document.body.classList.contains("large-view") && reading() === line, "Double press did not return to the list");
    file("15.txt").click();
    check(!content() && top(file("15.txt")) >= heading().getBoundingClientRect().bottom - 1, "Closing hid the file row");
    document.body.dataset.result = "passed";
  } catch (error) {
    document.body.dataset.result = error.message;
  }
});
observer.observe(view, {childList:true,subtree:true});
}
</script>
"""
    page = tmp_path / "files.html"
    shell = PAGE.replace("{outside}", "false").replace("<script nonce=", fixture + "<script nonce=", 1)
    page.write_text(shell + checks, "utf-8")
    body = chrome_page(tmp_path, page, "1000,900", project=shelf)
    assert 'data-result="passed"' in body, body


@pytest.mark.integration
def test_desktop_goal_milestones_open_one_at_a_time_and_keep_their_choice(tmp_path: Path) -> None:
    home = DashboardHome(tmp_path)
    shop = home.project("shop", "Spring shop", "Payment")
    root = shop / ".legion/state/goals" / GOAL / "milestones"
    write_tasks(root / MILESTONE, GOAL, MILESTONE, [("1", "Card form", "active", None)])
    planned, empty = "20260501-100200-b002", "20260501-100300-b003"
    write_json(root / planned / "milestone.json", item(planned, "Refunds", "planned", goalId=GOAL))
    write_tasks(root / planned, GOAL, planned, [("1", "Refund form", "planned", None)])
    write_json(root / empty / "milestone.json", item(empty, "Emails", "planned", goalId=GOAL))
    shelf = repo_key(shop) + "/goals"
    place = f"{shelf}/task:{GOAL}/{planned}/1"
    fixture = """
<script>
const goalReading = READING;
window.fetch = async path => Response.json(path.endsWith("/key") ? {key:"sample"} :
  path.endsWith("/limits") ? {subscriptions:[]} : goalReading);
</script>
""".replace("READING", json.dumps(browser_read(home, place)))
    checks = """
<script>
{
const view = document.querySelector("#view");
const visible = text => [...view.querySelectorAll(".goal-part.task")].some(row => row.textContent.includes(text) && row.getClientRects().length);
const milestone = text => [...view.querySelectorAll(".goal-part.milestone")].find(row => row.textContent.includes(text));
const check = (value, message) => { if (!value) throw Error(message); };
const observer = new MutationObserver(async () => {
  if (!view.querySelector(".goal-preview .goal-part")) return;
  observer.disconnect();
  try {
    check(milestone("Refunds").getAttribute("aria-expanded") === "true" && visible("Refund form") && !visible("Card form"),
      "The task link did not open just its milestone");
    check(milestone("Emails").tagName !== "BUTTON", "A milestone without parts is pressable");
    // Both halves of the line between two rows stand at one place.
    const edge = (row, side) => row.getBoundingClientRect().left + parseFloat(getComputedStyle(row, side).left);
    const joins = [...view.querySelectorAll(".goal-part:is(.rail-line,.rail-done) + .goal-part:not(.closing)")];
    check(joins.some(row => row.tagName === "BUTTON"), "No line meets a milestone that opens");
    for (const row of joins) check(edge(row, "::before") === edge(row.previousElementSibling, "::after"), "The line breaks above " + row.textContent);
    milestone("Payment").click();
    check(visible("Card form") && !visible("Refund form"), "Opening a milestone left its neighbour open");
    goalReading.data.read_at = "2026-08-20T12:00:00Z";
    await read();
    check(visible("Card form") && !visible("Refund form"), "A refresh lost the manually selected milestone");
    milestone("Payment").click();
    check(!visible("Card form") && !visible("Refund form"), "A second press did not close the milestone");
    document.body.dataset.result = "passed";
  } catch (error) {
    document.body.dataset.result = error.message;
  }
});
observer.observe(view, {childList:true,subtree:true});
}
</script>
"""
    page = tmp_path / "goals.html"
    shell = PAGE.replace("{outside}", "false").replace("<script nonce=", fixture + "<script nonce=", 1)
    page.write_text(shell + checks, "utf-8")
    body = chrome_page(tmp_path, page, "1000,900", place=place)
    assert 'data-result="passed"' in body, body


@pytest.mark.integration
def test_desktop_history_dates_stand_before_the_list_in_chrome(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop")
    archive_work(shop, "goal", GOAL)
    shelf = repo_key(shop) + "/history"
    fixture = """
<script>
window.fetch = async path => Response.json(path.endsWith("/key") ? {key:"sample"} :
  path.endsWith("/limits") ? {subscriptions:[]} : READING);
</script>
""".replace("READING", json.dumps(browser_read(place, shelf)))
    checks = """
<script>
{
const observer = new MutationObserver(() => {
  const custom = document.querySelector('#view [data-id="filter:custom"]');
  if (!custom) return;
  observer.disconnect();
  custom.click();
  const dates = document.querySelector(".history-range").getBoundingClientRect();
  const list = document.querySelector(".list-view").getBoundingClientRect();
  document.body.dataset.result = dates.height && dates.bottom <= list.top ? "passed" : "The dates stand below the list";
});
observer.observe(document.querySelector("#view"), {childList:true,subtree:true});
}
</script>
"""
    page = tmp_path / "history.html"
    page.write_text(PAGE.replace("{outside}", "false").replace("<script nonce=", fixture + "<script nonce=", 1) + checks, "utf-8")
    body = chrome_page(tmp_path, page, "1000,900", project=shelf)
    assert 'data-result="passed"' in body, body


@pytest.mark.integration
def test_desktop_document_tree_and_single_file_in_chrome(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop")
    document_git(shop, "init", "-q")
    for name in ("design/Zebra.txt", "design/Beta/b.py", "design/alpha/Z.txt", "design/alpha/inner/needle.txt", "README.md", "preview.html"):
        commit_document(shop, f"docs/{name}", f"Saved text for {name}")
    shelf = repo_key(shop) + "/documents"
    reading = browser_read(place, shelf)
    fixture = """
<script>
const documentReading = READING;
const [design, readme] = documentReading.display.documents.rows;
const template = design.files[0];
for (let i = 0; i < 1000; i++) {
  const name = "many/" + String(i).padStart(4, "0") + ".txt";
  design.files.push({...template, name, address:SHELF + "/design/" + name});
}
window.fetch = async path => {
  if (path.includes("/file?") && path.endsWith("preview.html")) return {ok:true, json:async () => ({box:"dt-" + "0".repeat(64)})};
  return Response.json(path.includes("/file?") ? {parts:["Saved file text"]} :
    path.endsWith("/key") ? {key:"sample"} : path.endsWith("/limits") ? {subscriptions:[]} : documentReading);
};
</script>
""".replace("READING", json.dumps(reading)).replace("SHELF", json.dumps(shelf))
    checks = """
<script>
{
const view = document.querySelector("#view");
const one = selector => view.querySelector(selector);
const byId = id => one('[data-id=' + JSON.stringify(id) + ']');
const check = (ok, message) => { if (!ok) throw Error(message); };
const names = () => [...view.querySelectorAll(".list-preview .file-button > span")].map(node => node.textContent);
const expect = (...expected) => check(names().join() === expected.join(), "Wrong visible rows: " + names().slice(0, 8));
const folder = name => [...view.querySelectorAll(".list-preview .folder")].find(node => node.querySelector("span").textContent === name);
const finder = one(".pack-search");
const observer = new MutationObserver(async () => {
  if (!byId("document:folder:design")) return;
  observer.disconnect();
  try {
    byId("document:folder:design").click();
    expect("alpha", "Beta", "many", "Zebra.txt");
    check(folder("many").textContent.includes("1000 files"), "The large folder has the wrong count");
    folder("many").click();
    const many = names();
    check(many.length === 1004 && many[3] === "0000.txt" && many[1002] === "0999.txt", "The large folder lost or misordered files");
    folder("alpha").click();
    expect("alpha", "inner", "Z.txt", "Beta", "many", "Zebra.txt");
    folder("inner").click();
    expect("alpha", "inner", "needle.txt", "Z.txt", "Beta", "many", "Zebra.txt");
    folder("Beta").click();
    expect("alpha", "Beta", "b.py", "many", "Zebra.txt");
    check(one(".file-button:not(.folder) .file-kind.html"), "Source code should use the code sign");
    finder.value = "needle";
    finder.dispatchEvent(new Event("input", {bubbles:true}));
    expect("alpha", "inner", "needle.txt", "Z.txt", "Beta", "many", "Zebra.txt");
    const match = one(".list-preview .found");
    check(match?.textContent === "needle.txt", "The nested match was not lit");
    match.parentElement.click();
    check(one(".file-content"), "The matching file did not open");
    one(".list-larger").click();
    check(one(".file-location").textContent === "design / alpha / inner", "Large view lost the folder path");
    one(".list-larger").click();
    folder("alpha").click();
    expect("alpha", "Beta", "many", "Zebra.txt");
    check(!one(".file-content"), "Closing a parent left its file open");
    finder.value = "";
    finder.dispatchEvent(new Event("input", {bubbles:true}));
    folder("Beta").click();
    one('.file-button:not(.folder)').click();
    design.files = design.files.filter(file => file.name !== "Beta/b.py");
    documentReading.data.read_at = "2026-08-20T12:00:00Z";
    await read();
    check(!one(".file-content") && !folder("Beta"), "Refresh left a removed file or folder open");
    const root = byId("document:file-text:README.md");
    check(root.querySelector(".stt").textContent === readme.files[0].sizeText, "A root document should show its size");
    root.click();
    check(one(".file-content") && one(".list-larger") && !one(".file-button"), "A root document did not open directly");
    byId("document:file-text:preview.html").click();
    check(one(".file-content") && !one(".file-button"), "A root HTML document still asked for a second press");
    await new Promise(resolve => setTimeout(resolve, 0));
    const frame = one(".file-content iframe");
    check(frame?.getAttribute("sandbox") === "allow-scripts" && frame.src.includes("/dashboard/box?"),
      "Opening a root HTML document did not start its sandboxed frame");
    document.body.dataset.result = "passed";
  } catch (error) {
    document.body.dataset.result = error.message;
  }
});
observer.observe(view, {childList:true,subtree:true});
}
</script>
"""
    page = tmp_path / "documents.html"
    shell = PAGE.replace("{outside}", "false").replace("<script nonce=", fixture + "<script nonce=", 1)
    page.write_text(shell + checks, "utf-8")
    body = chrome_page(tmp_path, page, "1000,900", project=shelf)
    assert 'data-result="passed"' in body, body


def nested_artifact(tmp_path: Path) -> tuple[str, dict, str]:
    place = DashboardHome(tmp_path)
    shop = place.project("shop")
    pack = artifact(shop)
    for name in ("screens/small-phone/needle.txt", "screens/form.txt", "recordings/call.txt", "notes.txt"):
        (pack / name).parent.mkdir(parents=True, exist_ok=True)
        (pack / name).write_text("File body", encoding="utf-8")
    shelf = repo_key(shop) + "/artifacts"
    return shelf, browser_read(place, shelf), f"pack:{shelf}/{PACK}"


@pytest.mark.integration
def test_desktop_artifact_folders_are_a_tree_in_chrome(tmp_path: Path) -> None:
    shelf, reading, row = nested_artifact(tmp_path)
    fixture = """
<script>
window.fetch = async path => Response.json(path.includes("/file?") ? {parts:["p File body"]} :
  path.endsWith("/key") ? {key:"sample"} : path.endsWith("/limits") ? {subscriptions:[]} : READING);
</script>
""".replace("READING", json.dumps(reading))
    checks = """
<script>
{
const view = document.querySelector("#view");
const check = (ok, message) => { if (!ok) throw Error(message); };
const names = () => [...view.querySelectorAll(".list-preview .file-button > span")].map(node => node.textContent).join();
const expect = expected => check(names() === expected, "Wrong visible rows: " + names());
const folder = name => [...view.querySelectorAll(".list-preview .folder")].find(node => node.querySelector("span").textContent === name);
const row = () => view.querySelector('[data-id=' + JSON.stringify(ROW) + ']');
const observer = new MutationObserver(() => {
  if (!row()) return;
  observer.disconnect();
  try {
    row().click();
    expect("recordings,screens,notes.txt");
    folder("screens").click();
    expect("recordings,screens,small-phone,form.txt,notes.txt");
    folder("screens").click();
    const finder = view.querySelector(".pack-search");
    finder.value = "needle";
    finder.dispatchEvent(new Event("input", {bubbles:true}));
    check(!row().closest(".pack-row")?.hidden && !row().hidden, "Search lost the artifact of a nested file");
    expect("recordings,screens,small-phone,needle.txt,form.txt,notes.txt");
    const match = view.querySelector(".list-preview .found");
    check(match?.textContent === "needle.txt", "The nested match was not lit");
    match.parentElement.click();
    view.querySelector(".list-larger").click();
    const location = view.querySelector(".file-location").textContent;
    check(location === "Evidence / screens / small-phone", "Wrong path above the file: " + location);
    document.body.dataset.result = "passed";
  } catch (error) {
    document.body.dataset.result = error.message;
  }
});
observer.observe(view, {childList:true,subtree:true});
}
</script>
""".replace("ROW", json.dumps(row))
    page = tmp_path / "tree.html"
    page.write_text(PAGE.replace("{outside}", "false").replace("<script nonce=", fixture + "<script nonce=", 1) + checks, "utf-8")
    body = chrome_page(tmp_path, page, "1400,900", project=shelf)
    assert 'data-result="passed"' in body, body


@pytest.mark.integration
def test_phone_artifact_folders_are_one_list_of_paths_in_chrome(tmp_path: Path) -> None:
    shelf, reading, row = nested_artifact(tmp_path)
    check = """
const view = document.querySelector("#view");
const pack = view.querySelector('[data-id=' + JSON.stringify(ROW) + ']');
if (pack && !view.querySelector(".file-buttons")) pack.click();
const names = [...view.querySelectorAll(".file-button > span:first-of-type")].map(node => node.textContent);
if (names.length) document.body.dataset.result = view.querySelector(".folder") ? "folder" : names.join("|");
""".replace("ROW", json.dumps(row))
    body = read_in_phone_chrome(tmp_path, reading, check, project=shelf)
    assert 'data-result="notes.txt|recordings/call.txt|screens/form.txt|screens/small-phone/needle.txt"' in body, body


@pytest.mark.integration
def test_phone_history_titles_get_three_lines_in_chrome(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop")
    archive_work(shop, "goal", GOAL)
    shelf = repo_key(shop) + "/history"
    reading = browser_read(place, shelf)
    [row] = reading["display"]["history"]["rows"]
    row["tags"] = ["all", "week"]
    row["title"] = "Fix the broken links on the help page that customers reported"
    check = """
const row = document.querySelector("[data-history] .it b");
if (row) document.body.dataset.result = getComputedStyle(row).webkitLineClamp;
"""
    assert 'data-result="3"' in read_in_phone_chrome(tmp_path, reading, check, project=shelf)


@pytest.mark.integration
def test_phone_scroll_reclaims_room_after_switching_requests(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    place.guardian("River")
    launch = place.launch("river", "Requests")
    place.handoff(launch.session_id, "- First request", "- Second request", "  " + "A long explanation. " * 50, "- Third request")
    reading = browser_read(place)
    assert len(reading["data"]["needs"]) == 3
    check = """
const titles = () => [...document.querySelectorAll(".need-title")];
if (titles().length !== 3) return;
disconnect();
titles()[1].click();
const y = titles()[2].getBoundingClientRect().top;
titles()[2].click();
const overview = document.querySelector("#view"), scroller = document.querySelector("main");
if (Math.abs(titles()[2].getBoundingClientRect().top - y) > 1 || !parseFloat(overview.style.getPropertyValue("--inline-before"))) {
  document.body.dataset.result = "the pressed title needs room";
  return;
}
scroller.scrollTop += 32;
scroller.dispatchEvent(new Event("scroll"));
document.body.dataset.result = overview.style.getPropertyValue("--inline-before") || "passed";
"""
    assert 'data-result="passed"' in read_in_phone_chrome(tmp_path, reading, check)


def read_in_phone_chrome(tmp_path: Path, reading: dict, check: str, **opening: str) -> str:
    fixture = """
<script>
window.fetch = async path => new Response(JSON.stringify(path.endsWith("/key") ? {key:"sample"} :
  path.endsWith("/limits") ? {subscriptions:[]} : READING));
</script>
""".replace("READING", json.dumps(reading))
    checks = """
<script>
{
const observer = new MutationObserver(() => {
  const disconnect = () => observer.disconnect();
  CHECK
  if (document.body.dataset.result) disconnect();
});
observer.observe(document.querySelector("#view"), {childList:true,subtree:true});
}
</script>
""".replace("CHECK", check)
    page = tmp_path / "phone.html"
    page.write_text(PAGE.replace("{outside}", "false").replace("<script nonce=", fixture + "<script nonce=", 1) + checks, "utf-8")
    return chrome_page(tmp_path, page, "500,844", **opening)


@pytest.mark.integration
def test_a_phone_folds_sections_and_keeps_the_choice(tmp_path: Path) -> None:
    place = drawn_home(tmp_path)
    reading = browser_read(place)
    stored = json.dumps({"key": "k", "selection": "all", "by": "project"})
    wide = opened(tmp_path, stored=stored, answer=reading)
    assert wide["folds"] == []
    phone = opened(tmp_path, stored=stored, answer=reading, viewport=390)
    folds = {name: (style, is_open, words) for name, style, is_open, words in phone["folds"]}
    assert folds["fold:needs-you"][:2] == ("fold need", True)
    assert folds["fold:limits"][1] is False
    assert phone["classes"].count("counts") == 0
    section_order = [name for name, *_ in phone["folds"] if name.startswith("fold:")]
    assert section_order == ["fold:needs-you", "fold:inbox", "fold:now", "fold:accounts", "fold:limits"]
    assert folds["fold:now"][1] is True
    assert folds["fold:accounts"][1] is False
    address = repo_key(tmp_path / "shop")
    project = opened(tmp_path, stored=json.dumps({"key": "k", "selection": f"project:{address}"}), answer=browser_read(place, address), viewport=390)
    assert [name for name, *_ in project["folds"]] == ["fold:needs-you", "fold:now", "fold:inbox", "fold:milestone", "fold:goals"]
    assert "0 of 1 milestone done" in project["texts"]

    closed = opened(tmp_path, stored=stored, answer=reading, viewport=390, click=("fold:needs-you",))
    again = opened(tmp_path, stored=stored, answer=reading, viewport=390, local=closed["local"])
    assert ["fold:needs-you", "fold need", False] in [fold[:3] for fold in again["folds"]]

    chosen = opened(tmp_path, stored=stored, answer=reading, viewport=390, focus="all", click=("all",))
    assert chosen["focused"] == "menu"


@pytest.mark.integration
def test_phone_project_now_uses_the_selected_project_before_the_reply(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    shop, blog = place.project("shop"), place.project("blog")
    shop_id, blog_id = repo_key(shop), repo_key(blog)
    place.run("shop-task", "river", shop, "Checkout")
    place.run("blog-task", "river", blog, "Release notes")
    kept = json.dumps({"key": "k", "selection": f"project:{shop_id}"})
    steps = [("open", "menu"), ("open", f"project:{blog_id}"), ("open", f"project:{blog_id}/overview"), ("refresh", browser_read(place, blog_id))]
    result = opened(tmp_path, stored=kept, answer=browser_read(place, shop_id), viewport=390, findSteps=steps)
    assert [(step["now"], step["nowOpen"]) for step in result["findResults"][-2:]] == [(["now/run:blog-task"], False)] * 2


@pytest.mark.integration
def test_phone_now_opens_one_project_and_restores_it_after_refresh_and_resize(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    shop, blog = place.project("shop"), place.project("blog")
    place.run("shop-task", "river", shop, "Checkout")
    place.run("blog-task", "river", blog, "Release notes")
    before = browser_read(place)
    shop_id, blog_id = (f"card:project:{repo_key(path)}" for path in (shop, blog))
    place.run("recent-task", "river", blog, "Add diagrams")
    after = browser_read(place)
    steps = [("open", shop_id), ("resize", 1400), ("resize", 390), ("open", blog_id), ("refresh", after), ("open", blog_id)]
    result = opened(tmp_path, stored=json.dumps({"key": "k", "selection": "all", "by": "project"}), answer=before, viewport=390, findSteps=steps)["findResults"]
    assert [step["selection"] for step in result] == ["all"] * len(steps)
    assert [step["inlineOpen"] for step in result] == [[shop_id], [shop_id], [shop_id], [blog_id], [blog_id], []]
    assert not any(step["opened"] for step in result)


@pytest.mark.integration
def test_desktop_now_opens_first_running_project_and_keeps_it_closed(tmp_path: Path) -> None:
    home = DashboardHome(tmp_path)
    shop = home.project("shop")
    home.run("checkout-1", "river", shop, "Checkout")
    key = f"project:{repo_key(shop)}"
    reading = browser_read(home)
    run = f"{key}/run:checkout-1"
    result = opened(
        tmp_path,
        stored=json.dumps({"key": "k", "by": "project", "selection": "all"}),
        answer=reading,
        findSteps=[("open", run), ("open", "card:" + key), ("refresh", reading), ("open", "card:" + key)],
    )
    assert [step["inlineOpen"] for step in result["findResults"]] == [["card:" + key, run], [], [], ["card:" + key, run]]
    assert all(step["selection"] == "all" and step["opened"] is None for step in result["findResults"])


@pytest.mark.integration
def test_desktop_now_keeps_the_project_being_read_when_its_runs_end(tmp_path: Path) -> None:
    home = DashboardHome(tmp_path)
    for name in ("shop", "garden"):
        home.run(f"{name}-1", "river", home.project(name), name)
    reading = browser_read(home)
    first, second = reading["display"]["overview"]["project"][:2]
    ended = json.loads(json.dumps(reading))
    ended["display"]["overview"]["project"][0]["now"]["running"] = 0
    assert second["now"]["running"]
    card = "card:" + first["id"]
    result = opened(tmp_path, stored=json.dumps({"key": "k", "by": "project", "selection": "all"}), answer=reading, findSteps=[("refresh", ended)])
    assert result["findResults"][0]["inlineOpen"] == [card]


@pytest.mark.integration
def test_desktop_back_from_the_whole_goal_returns_to_the_overview_row(tmp_path: Path) -> None:
    home = DashboardHome(tmp_path)
    shop = home.project("shop", "Shop goal")
    key = repo_key(shop)
    reading = browser_read(home, key)
    row = reading["display"]["project"]["in_work"]["goals"][0]["id"]
    project = f"project:{key}"
    result = opened(
        tmp_path,
        stored=json.dumps({"key": "k", "selection": project}),
        answer=reading,
        findSteps=[("open", row), ("open", "whole:" + row), ("settle-history", ""), ("back", None)],
    )["findResults"]
    assert result[1]["selection"] == project + "/goals"
    assert result[-1]["selection"] == project
    assert row in result[-1]["inlineOpen"]
    assert result[-1]["focus"] == "whole:" + row


@pytest.mark.integration
def test_phone_story_and_task_share_the_project_overview_list(tmp_path: Path) -> None:
    home = DashboardHome(tmp_path)
    home.guardian("River")
    shop = home.project("shop")
    launch = home.launch("river", "Payment page", shop)
    publish_launch(home.home, replace(launch, story="First line.\nSecond line.", story_at=time.time()))
    home.run("card-form-1", "river", shop, "Build the card form")
    key = repo_key(shop)
    reading = browser_read(home, key)
    story, task = f"now/chat:{launch.session_id}:{launch.conversation_id}", "now/run:card-form-1"
    result = opened(
        tmp_path,
        stored=json.dumps({"key": "k", "selection": f"project:{key}"}),
        answer=reading,
        viewport=390,
        findSteps=[("open", story), ("open", task), ("open", task)],
    )["findResults"]
    assert [step["inlineOpen"] for step in result] == [[story], [task], []]
    assert not any(step["opened"] for step in result)


@pytest.mark.integration
@pytest.mark.parametrize("status", [204, 409])
def test_phone_request_uses_the_existing_answer_and_keeps_the_inline_result(tmp_path: Path, status: int) -> None:
    home = DashboardHome(tmp_path)
    home.guardian("River")
    launch = home.launch("river", "Requests")
    home.handoff(launch.session_id, "- Merge the form\n  Answers: Done | Not now")
    reading = browser_read(home)
    reading["display"]["answers"] = {}
    [need] = reading["data"]["needs"]
    identifier = need["id"]
    updated = browser_read(home)
    updated["display"]["answers"] = {identifier: {"answer": "Done", "state": "new"}}
    result = opened(
        tmp_path,
        stored=json.dumps({"key": "k", "selection": "all", "by": "project"}),
        answer=reading,
        viewport=390,
        click=(f"need:{identifier}",),
        pressAnswer=f"detail:answer:{identifier}/1",
        answerAfter=updated,
        answerStatus=status,
    )
    body = json.dumps({"need": identifier, "answer": 1, "confirmed": need["confirmed"]}, separators=(",", ":"))
    assert result["answerRequest"] == ["/dashboard/answer", "POST", "same-origin", body]
    assert result["detailTitle"] is None
    assert "✓ Done" in result["texts"]
    if status == 409:
        assert result["notice"] == "Another answer was sent first. Nothing more was sent. ✓ Done"


@pytest.mark.integration
def test_both_views_name_an_unassigned_run(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    place.run("receipt", "", place.project("shop"), "Write the receipt")
    result = opened(tmp_path, stored=json.dumps({"key": "k", "selection": "all", "by": "project"}), answer=browser_read(place))
    assert result["texts"].count("Unassigned") == 3


@pytest.mark.integration
def test_phone_guardian_keeps_the_open_project_when_projects_move(tmp_path: Path) -> None:
    place = drawn_home(tmp_path)
    shop, blog = tmp_path / "shop", tmp_path / "blog"
    place.run("blog-work", "river", blog, "Check the release")
    reading = browser_read(place, "guardian:river")
    projects = [repo_key(shop), repo_key(blog)]
    order = {key: index for index, key in enumerate(projects)}
    reading["data"]["projects"].sort(key=lambda project: order.get(project["id"], len(order)))
    changed = {**reading, "data": {**reading["data"], "projects": reading["data"]["projects"][::-1]}}
    trigger = f"card:{projects[0]}"
    result = opened(
        tmp_path,
        stored=json.dumps({"key": "k", "selection": "guardian:river"}),
        answer=reading,
        viewport=390,
        findSteps=[("open", trigger), ("refresh", changed)],
    )
    assert [step["inlineOpen"] for step in result["findResults"]] == [[trigger], [trigger]]


@pytest.mark.integration
def test_phone_search_keeps_artifacts_open_after_refresh(tmp_path: Path) -> None:
    place, _, address, _, fixture = artifact_page(tmp_path)
    reading = browser_read(place, address)
    changed = {**reading, "data": {**reading["data"], "read_at": "2026-01-01T00:00:00Z"}}
    result = opened(
        tmp_path,
        stored=fixture["stored"],
        answer=reading,
        viewport=390,
        findSteps=[("query", "#"), ("open", fixture["click"][0]), ("refresh", changed)],
    )
    assert result["preview"] == "Evidence"


@pytest.mark.integration
def test_phone_focus_returns_to_page_list_on_redraw(tmp_path: Path) -> None:
    place = drawn_home(tmp_path)
    reading = browser_read(place)
    changed = {**reading, "data": {**reading["data"], "letters": []}}
    kept = json.dumps({"key": "k", "selection": "all"})
    steps = [("focus", "fold:inbox"), ("refresh", changed)]
    result = opened(tmp_path, stored=kept, answer=reading, viewport=390, findSteps=steps)
    assert result["findResults"][-1]["focus"] == "menu"


@pytest.mark.integration
def test_legacy_rows_with_blank_fields_render_in_the_project_and_history(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop", "Spring shop")
    folder = shop / ".legion/state/history"
    folder.mkdir(parents=True)
    (folder / "goals-2026.md").write_text(
        "| a | milestone |  | Spring shop | 2020-01-03 | done | Shipped | - |\n| b | goal |  | - | 2020-01-04 |  | Old result | - |\n",
        encoding="utf-8",
    )
    (folder / "backlog-2020.md").write_text("| idea | Gift cards | 2020-01-03 | dropped | No |\n", encoding="utf-8")
    key = repo_key(shop)
    project = opened(tmp_path, stored=json.dumps({"key": "k", "by": "project", "selection": f"project:{key}"}), answer=browser_read(place, key), click=(f"goal:{GOAL}",))
    assert project["status"] == ""
    assert project["detailTitle"] is None
    assert "Spring shop" in project["texts"]
    assert project["largeLabel"] is None
    assert "1 of 1 milestone done" in project["texts"]

    address = f"{key}/history"
    reading = browser_read(place, address)
    row = next(row for row in history_rows(reading) if row["mark"] == "goal")
    history = opened(
        tmp_path,
        stored=json.dumps({"key": "k", "by": "project", "selection": f"project:{address}", "listFilter": "all"}),
        answer=reading,
        click=(row["id"],),
    )
    assert history["status"] == ""
    later, earlier = history["days"]
    assert "Saturday" in later
    assert "4 January 2020" in later
    assert "[goal icon]" in later
    assert "Gift cards" not in later
    assert "Friday" in earlier
    assert "3 January 2020" in earlier
    assert "[milestone icon]" in earlier
    assert "Gift cards" in earlier
    assert "[backlog icon]" in earlier
    assert "removed" in earlier
    assert "it off" in history["classes"]
    assert history["detailTitle"] == ""
    assert "Goal · done · 4 January 2020" in history["texts"]
    assert "Old result" in history["texts"]


@pytest.mark.integration
@pytest.mark.parametrize("history", ["empty", "damaged", "mixed"])
def test_history_distinguishes_empty_and_damaged_lists(tmp_path: Path, history: str) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop")
    folder = shop / ".legion/state/history"
    folder.mkdir(parents=True)
    damaged = "20260901-1010-goal-cards.md"
    if history != "empty":
        (folder / damaged).write_text("---\nlegion-history: bad\n", encoding="utf-8")
    if history == "mixed":
        (folder / "goals-2026.md").write_text("| old | goal | Spring shop | - | 2026-01-04 | done | Shipped | - |\n", encoding="utf-8")

    key = repo_key(shop)
    address = f"{key}/history"
    selection = f"project:{address}"
    result = opened(tmp_path, stored=json.dumps({"key": "k", "by": "project", "selection": selection, "listFilter": "all"}), answer=browser_read(place, address))
    assert result["status"] == ""
    count = {"empty": "0", "damaged": "", "mixed": "1"}[history]
    texts = result["texts"]
    assert texts[texts.index("History") + 1 : texts.index("Guardians")] == ([count] if count else [])
    assert ("No closed items." in texts) is (history == "empty")
    assert ("Not known" in texts) is (history == "damaged")
    assert any(damaged + ": not a history header" in text for text in texts) is (history != "empty")
    assert ("Spring shop" in texts) is (history == "mixed")


@pytest.mark.integration
def test_history_rows_sharing_a_note_keep_their_own_identity_on_redraw(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop")
    folder = shop / ".legion/state/history"
    (folder / "notes").mkdir(parents=True)
    (folder / "notes/d001.md").write_bytes(b"Old note\n")
    rows = (
        "| a | milestone | First | - | 2026-07-19 | done | First result | notes/d001.md |\n"
        "| b | milestone | Second | - | 2026-07-19 | done | Second result | notes/d001.md |\n"
        "| 1 | task | Same task | - | 2026-07-19 | done | Done once | - |\n"
        "| 1 | task | Same task | - | 2026-07-19 | done | Done twice | - |\n"
    )
    (folder / "goals-2026.md").write_text(rows, encoding="utf-8")
    (folder / "backlog-2026.md").write_text("| idea | Old idea | 2026-07-19 | removed | Moved away |\n", encoding="utf-8")
    address = f"{repo_key(shop)}/history"
    listing = browser_read(place, address)
    rows = history_rows(listing)
    assert len({row["id"] for row in rows}) == len(rows)
    first = next(row for row in rows if row["title"] == "First")
    result = opened(
        tmp_path,
        stored=json.dumps({"key": "k", "by": "project", "selection": f"project:{address}", "listFilter": "all"}),
        answer=listing,
        detailAnswer=browser_read(place, first["place"]),
        click=(first["id"],),
    )
    assert result["previewTitles"] == ["First", "First"]
    assert "First result" in result["texts"]
    assert "Loading…" in result["texts"]
    assert "Old note" in result["texts"]
    assert "removed" in result["texts"]
    twins = [row for row in rows if row["title"] == "Same task"]
    for twin in twins:
        key = twin["id"]
        selected = opened(
            tmp_path,
            stored=json.dumps({"key": "k", "selection": f"project:{address}", "listFilter": "all"}),
            answer=listing,
            click=(key,),
        )
        restored = opened(tmp_path, stored=selected["stored"][TAB], answer=listing)
        assert restored["opened"] == key
        assert restored["preview"] == "Same task"
        assert restored["texts"].count(twin["subtitle"]) == 2


@pytest.mark.integration
@pytest.mark.parametrize("change", ["show", "damaged", "failed", "unreadable", "lost", "close", "other"])
def test_history_file_opens_as_text_and_late_reads_leave_the_chosen_preview(tmp_path: Path, change: str) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop")
    folder = shop / ".legion/state/history"
    (folder / "first").mkdir(parents=True)
    (folder / "second").mkdir()
    (folder / "first/d001.md").write_text("## First\n\n<img> https://example.invalid\n", encoding="utf-8")
    (folder / "second/d001.md").write_text("The second file\n", encoding="utf-8")
    (folder / "goals-2026.md").write_text(
        "| one | goal | First | - | 2026-02-04 | done | result | first/d001.md |\n| two | goal | Second | - | 2026-02-03 | done | result | second/d001.md |\n",
        encoding="utf-8",
    )
    address = f"{repo_key(shop)}/history"
    selection = f"project:{address}"
    listing = browser_read(place, address)
    file = f"{address}/first/d001.md"
    by_title = {row["title"]: row["id"] for row in history_rows(listing)}
    first, second = by_title["First"], by_title["Second"]
    detail = browser_read(place, file)
    after = None
    if change in ("damaged", "lost"):
        (folder / "first/d001.md").unlink()
        if change == "damaged":
            detail = browser_read(place, file)
        else:
            after = browser_read(place, file)
    if change == "failed":
        after = browser_read(place, file)
        after["display"]["history"].update(failed=file, opened=None, rows=[], read_failed=True)
    if change == "unreadable":
        (folder / "first/d001.md").write_bytes(b"\xff")
        detail = browser_read(place, file)
    result = opened(
        tmp_path,
        stored=json.dumps({"key": "k", "by": "project", "selection": selection, "listFilter": "all"}),
        answer=listing,
        detailAnswer=detail,
        then=after,
        click=(first, second) if change == "other" else (first,),
        close=change == "close",
    )
    assert ["/dashboard/view?" + urlencode({"place": file}), "Bearer k"] in result["requests"]
    assert result["status"] == ""
    assert json.loads(result["stored"][TAB])["selection"] == selection
    if change in ("show", "failed"):
        assert result["opened"] == first
        assert result["previewTitle"] == "First"
        assert "First" in result["texts"]
        assert "h5" in result["tags"]
        assert "<img> https://example.invalid" in result["texts"]
        assert "https://example.invalid" not in result["links"]
        assert result["notice"] == ""
    elif change == "unreadable":
        assert result["detailTitle"] == "First"
        assert "This old note cannot be opened here." in (result["historyMessage"] or "")
    elif change in ("close", "other"):
        assert "<img> https://example.invalid" not in result["texts"]
        assert result["opened"] == (second if change == "other" else None)
    else:
        assert result["opened"] is None
        assert result["detailTitle"] is None
        assert result["notice"] == '"First" is no longer shown.'
        assert any("history/first/d001.md: This old note cannot be opened here. the file is missing" in line for line in result["texts"])


@pytest.mark.integration
def test_a_missing_history_file_closes_beside_an_unrelated_bad_file(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop")
    folder = shop / ".legion/state/history"
    folder.mkdir(parents=True)
    note = folder / "20260204-1300-goal-example.md"
    note.write_text(
        f'---\nlegion-history: 1\nkind: "goal"\nid: "{GOAL}"\ntitle: "First"\noutcome: "done"\nclosed: "2026-02-04T13:00:00Z"\n---\n> First result\n',
        encoding="utf-8",
    )
    shelf = f"{repo_key(shop)}/history"
    address = f"{shelf}/{note.name}"
    before = browser_read(place, shelf)
    detail = browser_read(place, address)
    [row] = history_rows(before)
    note.unlink()
    (folder / "20260204-1301-goal-bad.md").write_text("---\nlegion-history: broken\n", encoding="utf-8")
    result = opened(
        tmp_path,
        stored=json.dumps({"key": "k", "selection": f"project:{shelf}", "listFilter": "all"}),
        answer=before,
        detailAnswer=detail,
        then=browser_read(place, address),
        click=(row["id"],),
    )
    assert result["detailTitle"] is None
    assert result["notice"] == '"First" is no longer shown.'


@pytest.mark.integration
def test_the_script_builds_only_known_tags(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop")
    identifier = "20260501-100200-a004"
    write_json(shop / f".legion/state/backlog/{identifier}.json", item(identifier, "Idea", "open", origin="owner", reason="Preview\n\n**Full** fixture reason"))
    address = f"{repo_key(shop)}/backlog"
    reading = browser_read(place, address)
    detail = browser_read(place, f"{address}/{identifier}")
    detail["display"]["project"]["backlog"]["preview"]["sections"][0]["text"] = {
        "parts": [
            ["h4", None, "Heading"],
            ["ol", 3, ["li", None, "First"]],
            ["img", "https://example.invalid/image"],
            ["constructor", None, "Unknown"],
            ["a", "javascript:sample", "Unsafe"],
            ["a", "https://example.invalid/guide", "Guide"],
            ["span", "number", "12"],
            ["span", "some-style", "Plain"],
        ]
    }
    result = opened(
        tmp_path,
        stored=json.dumps({"key": "k", "by": "project", "selection": f"project:{address}"}),
        answer=reading,
        detailAnswer=detail,
        click=(f"backlog:{identifier}",),
    )

    assert not any("**Full**" in text for text in result["texts"])
    assert "h4" in result["tags"]
    assert (result["listStarts"], ["h4", "Heading"] in result["textNodes"]) == ([3], True)
    assert "img" not in result["tags"]
    assert "constructor" not in result["tags"]
    assert result["anchors"] == [["https://example.invalid/guide", "_blank", "noopener noreferrer"]]
    assert "syntax-number" in result["classes"]
    assert "some-style" not in result["classes"]


@pytest.mark.integration
def test_titles_descriptions_story_and_needs_stay_plain(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    place = DashboardHome(tmp_path)
    place.guardian("River")
    shop = place.project("shop", "**A goal**")
    folder = shop / f".legion/state/goals/{GOAL}"
    write_json(folder / "goal.json", item(GOAL, "**A goal**", "active", description="**Description**"))
    (folder / "goal.md").write_text("> # Real heading\n", encoding="utf-8")
    launch = place.launch("river", "Requests", shop)
    place.handoff(launch.session_id, "- shop: **Need**")
    publish_launch(place.home, replace(launch, story="**The story**", story_at=time.time()))
    key = repo_key(shop)
    result = opened(
        tmp_path,
        stored=json.dumps({"key": "k", "by": "project", "selection": f"project:{key}"}),
        answer=browser_read(place, key),
        detailAnswer=browser_read(place, f"{key}/goals/goal:{GOAL}"),
        then=browser_read(place, f"{key}/goals/goal:{GOAL}"),
        click=(f"goal:{GOAL}", f"whole:goal:{GOAL}"),
    )
    for text in ("**A goal**", "**Description**", "**The story**", "**Need**", "Real heading"):
        assert text in result["texts"]
    assert "h4" in result["tags"]


@pytest.mark.integration
@pytest.mark.parametrize("keep_project", [True, False])
def test_a_finished_goal_closes_its_preview(tmp_path: Path, keep_project: bool) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop", "Spring shop", "Payment")
    address = f"{repo_key(shop)}/goals"
    selection = f"project:{address}"
    before = browser_read(place, address)
    after = browser_read(place, address)
    if keep_project:
        archive_work(shop, "goal", GOAL)
        shutil.rmtree(shop / f".legion/state/goals/{GOAL}")
        after = browser_read(place, f"{address}/goal:{GOAL}")
    else:
        after["data"]["projects"] = []
        after["data"].pop("project")
        after["display"].pop("project")
    result = opened(
        tmp_path,
        stored=json.dumps({"key": "k", "by": "project", "selection": selection}),
        answer=before,
        detailAnswer=after,
        click=(f"goal:{GOAL}",),
    )
    assert result["opened"] is None
    if keep_project:
        assert result["notice"] == '"Spring shop" is no longer in Goals. Look for it in History.'
        assert "No open goals" in result["texts"]
    else:
        assert "Showing All work." in result["notice"]
    assert json.loads(result["stored"][TAB])["selection"] == (selection if keep_project else "all")


@pytest.mark.integration
@pytest.mark.parametrize("close", [False, True])
def test_a_project_run_reads_its_milestone_while_open(tmp_path: Path, close: bool) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop", "Spring shop", "Payment")
    folder = shop / f".legion/state/goals/{GOAL}/milestones/{MILESTONE}"
    description = "Customers can pay by card."
    write_json(folder / "milestone.json", item(MILESTONE, "Payment", "active", goalId=GOAL, description=description))
    write_tasks(folder, GOAL, MILESTONE, [("1", "Card form", "active", None)])
    place.run("form", "river", shop, "Build the form", task_key=f"{MILESTONE}/1")
    key = repo_key(shop)
    before = browser_read(place)
    late = browser_read(place, key)
    if close:
        late["data"]["projects"][0]["name"] = "Stale name"
    result = opened(
        tmp_path,
        stored=json.dumps({"key": "k", "by": "project", "selection": "all"}),
        answer=before,
        detailAnswer=late,
        click=(f"project:{key}/run:form",) * (2 if close else 1),
    )
    assert ["/dashboard/view?place=" + key, "Bearer k"] in result["requests"]
    if close:
        assert "Stale name" not in result["texts"]
        assert result["opened"] is None
    else:
        assert late["display"]["work"]["run:form"]["taskMilestone"] == f"milestone:{GOAL}/{MILESTONE}"
        assert ["b", "", "Payment"] in result["inlineNodes"]
        assert ["p", "purpose", "Customers need it."] in result["inlineNodes"]
        assert result["detailTitle"] is None


@pytest.mark.integration
@pytest.mark.parametrize(
    ("state", "options", "badge", "color", "active", "ended", "started"),
    [
        ("running", {}, "Running", "running", True, False, True),
        ("running", {"minutes": 6, "effort": "medium"}, "Overdue !", "low", True, False, True),
        ("starting", {"minutes": 6}, "Did not start", "low", False, False, False),
        ("running", {"watched": False}, "No watcher", "low", False, False, True),
        ("done", {"model": "fixture-5.6", "effort": "high"}, "Finished", "done", False, True, True),
        ("failed", {}, "Failed", "danger", False, True, False),
        ("stopped", {}, "Stopped", "low", False, True, True),
        ("lost", {}, "Lost", "danger", False, True, True),
    ],
)
def test_run_detail_shows_model_and_the_lifecycle_for_its_state(tmp_path: Path, state: str, options: dict, badge: str, color: str, active: bool, ended: bool, started: bool) -> None:
    place = DashboardHome(tmp_path)
    place.guardian("River")
    shop = place.project("shop")
    place.run("form", "river", shop, "Build the form", state=state, expected=5, **options)
    if ended and not started:
        place.change("UPDATE dispatches SET started_at = NULL WHERE id = 'form'")
    key = repo_key(shop)
    result = opened(
        tmp_path,
        stored=json.dumps({"key": "k", "by": "project", "selection": f"project:{key}"}),
        answer=browser_read(place, key),
        click=("now/run:form",),
    )
    nodes = result["inlineNodes"]
    assert ["span", "model", options.get("model", "Default of the account")] in nodes
    effort = options.get("effort")
    assert [text for _, style, text in nodes if style == "level"] == ([effort] if effort else [])
    assert (["span", "", badge] in nodes) is ended
    assert (["span", "", "Late by"] in nodes) is (badge == "Overdue !")
    assert any(style == f"bar {color}" for _, style, _ in nodes) is active
    assert (["span", "", "Expected end"] in nodes) is active
    assert (["span", "", "River reads the result"] in nodes) is (ended and started)
    if ended and state != "done":
        assert ["li", f"past {color}", None] in nodes


@pytest.mark.integration
def test_desktop_milestone_in_work_shows_parts_without_a_panel(tmp_path: Path) -> None:
    home = DashboardHome(tmp_path)
    shop = home.project("shop", "Spring shop", "Payment")
    folder = shop / f".legion/state/goals/{GOAL}/milestones/{MILESTONE}"
    write_tasks(folder, GOAL, MILESTONE, [("1", "Check the card form", "waiting", "A test receipt")])
    task = folder / "tasks/1.json"
    write_json(task, {**json.loads(task.read_bytes()), "description": "A test receipt"})
    key = repo_key(shop)
    row = f"milestone:{GOAL}/{MILESTONE}"
    result = opened(
        tmp_path,
        stored=json.dumps({"key": "k", "selection": f"project:{key}"}),
        answer=browser_read(home, key),
        findSteps=[("open", row)],
    )
    assert result["findResults"][-1]["inlineOpen"] == [row]
    assert result["detailTitle"] is None
    assert {"Check the card form", "Waiting for: A test receipt"} <= set(result["texts"])
    notes = [text for tag, _, text in result["inlineNodes"] if tag == "em"]
    assert notes == ["A test receipt", "Waiting for: A test receipt"]


@pytest.mark.integration
def test_the_current_milestone_without_a_goal_opens_its_details(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop")
    parent = shop / f".legion/state/goals/{SMALL_GOAL}"
    write_json(parent / "goal.json", item(SMALL_GOAL, "On its own", "planned"))
    write_json(parent / f"milestones/{MILESTONE}/milestone.json", item(MILESTONE, "Publish the guide", "active", goalId=SMALL_GOAL))
    key = repo_key(shop)
    result = opened(
        tmp_path,
        stored=json.dumps({"key": "k", "by": "project", "selection": f"project:{key}"}),
        answer=browser_read(place, key),
        click=(f"milestone:{SMALL_GOAL}/{MILESTONE}",),
    )
    assert result["detailTitle"] is None
    assert "Open the whole milestone" in result["texts"]


@pytest.mark.integration
def test_an_open_overview_milestone_disappears_when_dropped(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop", "Spring shop", "Payment")
    key = repo_key(shop)
    before = browser_read(place, key)
    path = shop / f".legion/state/goals/{GOAL}/milestones/{MILESTONE}/milestone.json"
    write_json(path, item(MILESTONE, "Payment", "dropped", goalId=GOAL))
    result = opened(
        tmp_path,
        stored=json.dumps({"key": "k", "selection": f"project:{key}"}),
        answer=before,
        findSteps=[("open", f"milestone:{GOAL}/{MILESTONE}"), ("refresh", browser_read(place, key))],
    )
    assert not result["findResults"][-1]["inlineOpen"]
    assert result["detailTitle"] is None


@pytest.mark.integration
def test_milestones_with_the_same_id_open_under_their_own_goal(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop", "Spring shop", "Payment")
    other = "20260501-110000-a002"
    folder = shop / ".legion/state/goals" / other
    write_json(folder / "goal.json", item(other, "Second shop", "active"))
    write_json(folder / "milestones" / MILESTONE / "milestone.json", item(MILESTONE, "Shipping", "active", goalId=other))
    key = repo_key(shop)
    reading = browser_read(place, key)
    steps = reading["display"]["project"]["in_work"]["milestones"]
    assert [row["id"] for row in steps] == [f"milestone:{GOAL}/{MILESTONE}", f"milestone:{other}/{MILESTONE}"]
    assert [row["goal"]["title"] for row in steps] == ["Spring shop", "Second shop"]
    result = opened(
        tmp_path,
        stored=json.dumps({"key": "k", "selection": f"project:{key}"}),
        answer=reading,
        findSteps=[("open", steps[1]["id"])],
    )
    assert result["findResults"][-1]["inlineOpen"] == [steps[1]["id"]]
    assert "Part of the goal" in result["texts"]


@pytest.mark.integration
@pytest.mark.parametrize("on_project", [False, True])
def test_run_link_opens_its_milestone_in_the_project_overview(tmp_path: Path, on_project: bool) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop", "Spring shop", "Payment")
    folder = shop / f".legion/state/goals/{GOAL}/milestones/{MILESTONE}"
    write_tasks(folder, GOAL, MILESTONE, [("1", "Card form", "active", None)])
    place.run("form", "river", shop, "Build the form", task_key=f"{MILESTONE}/1")
    key = repo_key(shop)
    page = f"project:{key}"
    prefix = "now" if on_project else page
    detail = browser_read(place, key)
    result = opened(
        tmp_path,
        stored=json.dumps({"key": "k", "by": "project", "selection": page if on_project else "all"}),
        answer=detail if on_project else browser_read(place),
        detailAnswer=detail,
        click=(f"{prefix}/run:form",),
        findSteps=[("refresh", detail), ("open", "show:run:form")],
    )
    step = result["findResults"][-1]
    assert step["selection"] == page
    assert f"milestone:{GOAL}/{MILESTONE}" in step["inlineOpen"]
    assert step["opened"] is None


@pytest.mark.integration
def test_task_link_keeps_its_saved_words_in_goals(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop", "Spring shop", "Payment")
    folder = shop / f".legion/state/goals/{GOAL}/milestones/{MILESTONE}"
    write_tasks(folder, GOAL, MILESTONE, [("1", "Refund form", "done", None)])
    (folder / "tasks/1.md").write_text("**Keep** <this>\n\n  as written.", encoding="utf-8")
    task = f"task:{GOAL}/{MILESTONE}/1"
    address = f"{repo_key(shop)}/goals/{task}"
    result = opened(tmp_path, hash="#" + urlencode({"code": "fresh", "place": address}), answer=browser_read(place, address))
    assert result["preview"] == "Spring shop"
    assert any(key == f"goal-preview:{task}" and title == "Refund form" for key, _, title in result["goalParts"])
    assert "strong" in result["tags"]
    assert {"Keep", " <this>", "as written."} <= set(result["texts"])


@pytest.mark.integration
def test_a_late_browser_read_keeps_goals_open(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop", "Spring shop", "Payment")
    key = repo_key(shop)
    result = opened(
        tmp_path,
        stored=json.dumps({"key": "k", "by": "project", "selection": f"project:{key}"}),
        answer=browser_read(place, key),
        late=browser_read(place),
        click=(f"goal:{GOAL}", f"whole:goal:{GOAL}"),
    )
    assert json.loads(result["stored"][TAB])["selection"] == f"project:{key}/goals"
    assert "Goals" in result["texts"]
    assert result["notice"] == ""


@pytest.mark.integration
def test_an_opening_code_wins_over_the_kept_key(tmp_path: Path) -> None:
    result = opened(tmp_path, hash="#code=fresh&by=project", stored=KEPT)
    assert result["requests"][0] == ["/dashboard/key", "Bearer fresh"]
    assert "Bearer old-key" not in [bearer for _, bearer in result["requests"]]
    assert json.loads(result["stored"][TAB]) == {"key": "new-key", "by": "project", "selection": "all"}


@pytest.mark.integration
def test_a_refused_key_is_dropped_and_explained(tmp_path: Path) -> None:
    result = opened(tmp_path, stored=KEPT, service=403)
    assert result["status"] == RESTARTED
    assert result["stored"] == {}


@pytest.mark.integration
def test_a_silent_service_keeps_the_key_and_says_what_to_do(tmp_path: Path) -> None:
    result = opened(tmp_path, stored=KEPT, service="gone")
    assert result["status"] == "Read failed. The dashboard is not up to date. If Legion was restarted, open Dashboard in Legion or run legion dashboard."
    assert TAB in result["stored"]


@pytest.mark.integration
def test_a_reload_draws_the_chosen_project(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop", "Open the spring shop", "Payment")
    folder = shop / f".legion/state/goals/{GOAL}/milestones/{MILESTONE}"
    write_json(folder / "tasks/1.json", item("1", "Check refunds", "paused", goalId=GOAL, milestoneId=MILESTONE, description="Check the total.", pauseNote="Review the receipt."))
    chosen = f"project:{repo_key(shop)}"
    result = opened(tmp_path, stored=json.dumps({"key": "old-key", "by": "project", "selection": chosen}), answer=browser_read(place, repo_key(shop)), click=(f"milestone:{GOAL}/{MILESTONE}",))
    assert (result["status"], result["projects"]) == ("", ["shop"])
    assert all(line in result["texts"] for line in ("Check the total.", "Review the receipt."))


@pytest.mark.integration
def test_page_choices_without_an_open_item_leave_back_to_the_browser(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop")
    project = f"project:{repo_key(shop)}"
    steps = [("open", project), ("open", project + "/overview"), ("open", "all"), ("back", "")]
    result = opened(tmp_path, stored=json.dumps({"key": "k", "selection": "all"}), answer=browser_read(place), findSteps=steps)
    assert [step["selection"] for step in result["findResults"]] == ["all", project, "all", "all"]
    assert result["historyIndex"] == 0
    assert result["historyEntries"] == [[None, "/previous"], [None, "/dashboard"]]


@pytest.mark.integration
@pytest.mark.parametrize("code", ["expired", ""])
def test_a_refused_opening_code_drops_the_earlier_choice(tmp_path: Path, code: str) -> None:
    result = opened(tmp_path, hash=f"#code={code}&by=project", stored=KEPT, service=403)
    assert [path for path, _ in result["requests"]] == ["/dashboard/key"]
    assert result["stored"] == {}
    assert result["status"] == "Run legion dashboard again."


@pytest.mark.integration
def test_a_missing_project_is_forgotten_at_once(tmp_path: Path) -> None:
    result = opened(tmp_path, stored=KEPT, service=404)
    assert json.loads(result["stored"][TAB])["selection"] == "all"


@pytest.mark.integration
def test_a_new_tab_has_no_key(tmp_path: Path) -> None:
    result = opened(tmp_path)
    assert result["requests"] == []
    assert result["status"] == "Run legion dashboard again."


@pytest.mark.integration
def test_the_browser_shows_awkward_lines_as_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    place = DashboardHome(tmp_path)
    place.guardian("River")
    shop = place.project("shop")
    session = place.chat("river", "Payment page", shop, minutes=90)
    place.letter(shop, "Which card brands do we accept?")
    place.handoff(
        session.id,
        "- shop: <img src=x onerror=alert(1)> **merge** it <https://example.com/pull/1>",
        "  Red \x1b[31m text \u202e and <script>alert(2)</script>.",
        "  Signed: https://example.com/a?sig=secret",
        "  Answers: Done | Not now",
        "- Rent a host [here](javascript:alert(3)) <https://user:secret@example.com/>",
        "- Open other:<ftp://example.org>//example.org",
    )
    old = place.chat("river", "Old", shop, minutes=20000)
    place.handoff(old.id, "- shop: An old question <https://example.com/old>", days=8)
    reading = browser_read(place)
    reading["display"]["answers"] = {}
    needs = reading["data"]["needs"]
    stored = json.dumps({"key": "k", "by": "project", "selection": "all"})
    result = opened(Path(place.root), stored=stored, answer=reading, click=(f"need:{needs[0]['id']}",))

    assert needs[0]["details"] == "Red \\x1b[31m text \\u202e and <script>alert(2)</script>.\nSigned: [link removed]"
    assert "secret" not in json.dumps(reading) + " ".join(result["texts"])
    assert all(need["text"] in result["texts"] for need in needs if not need["older"])
    assert needs[0]["details"] in result["texts"]
    assert ["button", "first", "Done"] in result["inlineNodes"]
    assert result["links"] == ["https://example.com/pull/1"]
    assert "Needs you" in result["texts"]
    assert "◆ 3" in result["texts"]
    assert reading["data"]["letters"][0]["first_line"] == "Which card brands do we accept?"
    assert result["status"] == ""
    assert "Inbox" in result["texts"]
    assert "Which card brands do we accept?" in result["texts"]


@pytest.mark.integration
def test_the_browser_link_of_a_markdown_like_line_is_the_checked_address(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    place = DashboardHome(tmp_path)
    place.guardian("River")
    session = place.chat("river", "Payment page")
    place.handoff(session.id, "- Read https://one.example/[go](https://two.example)", "- [https://one.example](https://two.example)")
    reading = browser_read(place)

    result = opened(Path(place.root), stored=json.dumps({"key": "k", "by": "project", "selection": "all"}), answer=reading, click=tuple(f"need:{need['id']}" for need in reading["data"]["needs"]))

    assert result["links"] == ["https://one.example/[go](https://two.example)", "https://two.example"]
    assert "https://one.example/go" not in " ".join(result["texts"])
    assert "https://one.example" not in result["texts"]


@pytest.mark.integration
def test_the_browser_draws_each_page_and_its_older_lines(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    place = drawn_home(tmp_path)
    old = place.chat("river", "Old", tmp_path / "shop", minutes=20000)
    place.handoff(old.id, "- shop: An old question <https://example.com/old>", days=8)
    reading = browser_read(place)
    old_id = next(need["id"] for need in reading["data"]["needs"] if need["older"])
    for selection in ("all", "guardian:river", f"project:{repo_key(tmp_path / 'shop')}"):
        result = opened(Path(place.root), stored=json.dumps({"key": "k", "by": "project", "selection": selection}), answer=reading, click=("older", f"need:{old_id}"))
        assert result["detailTitle"] is None
        assert result["status"] == ""
        assert "An old question" in result["texts"]
        assert result["links"] == ["https://example.com/old"]
        assert "ask" in result["classes"]
        assert "Merge pull request 612" in result["texts"]
        if selection == "all":
            assert "Quiet · blog, garden, Fern, Moss, Stone" in result["texts"]


@pytest.mark.integration
def test_plan_can_review_a_commit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    place = DashboardHome(tmp_path)
    place.guardian("River")
    shop = place.project("shop")
    place.run("plan-1", "river", shop, "Decide how filters work", mode="review", kind="plan")
    place.run("research-1", "river", shop, "Find filter options", kind="research")
    place.run("build-1", "river", shop, "Add the filters", kind="build")
    place.run("check-1", "river", shop, "Fresh eyes on the filters", kind="check")
    place.run("old-1", "river", shop, None)
    place.change("UPDATE dispatches SET request = json_remove(request, '$.kind', '$.task') WHERE id = 'old-1'")
    address = repo_key(shop)

    reading = browser_read(place, address)
    result = opened(tmp_path, stored=json.dumps({"key": "k", "by": "project", "selection": f"project:{address}"}), answer=reading)
    assert "Decide how filters work" in result["texts"]
    assert not any(word.startswith("Plan ") for word in result["texts"])
    assert "Untitled run" in result["texts"]
    assert any(word.startswith("Work ") for word in result["texts"])
    signs = {sign["aria-label"]: (sign["class"], sign["parts"]) for sign in result["signs"]}
    assert all(sign["viewBox"] == "0 0 16 16" and sign["role"] == "img" for sign in result["signs"])
    assert signs == {
        "Research": ("run-kind-sign id", [["circle", {"cx": 6.9, "cy": 6.9, "r": 4.6}], ["path", {"d": "M10.4 10.4l3.6 3.6"}]]),
        "Plan": ("run-kind-sign id", [["path", {"d": "M6 4h7.5M6 8h7.5M6 12h5"}], ["path", {"d": "M2.6 4h.3M2.6 8h.3M2.6 12h.3", "stroke-width": 2}]]),
        "Build": ("run-kind-sign running", [["circle", {"cx": 8, "cy": 8, "r": 6.2}], ["path", {"d": "M6.6 5.4l4 2.6-4 2.6z", "fill": "currentColor", "stroke": "none"}]]),
        "Check": ("run-kind-sign review", [["path", {"d": "M1.5 8S4 3.8 8 3.8 14.5 8 14.5 8 12 12.2 8 12.2 1.5 8 1.5 8z"}], ["circle", {"cx": 8, "cy": 8, "r": 1.9}]]),
    }
    assert "In progress" not in result["texts"]


@pytest.mark.integration
def test_the_browser_draws_now_as_story_windows_and_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    place = DashboardHome(tmp_path)
    place.guardian("River")
    shop = place.project("shop")
    launch = place.launch("river", "Requests", shop)
    publish_launch(place.home, replace(launch, story="First.\nSecond.", story_at=time.time(), working=False))
    place.run("cards-1", "river", shop, "Test cards")

    result = opened(tmp_path, stored=json.dumps({"key": "k", "by": "project", "selection": f"project:{repo_key(shop)}"}), answer=browser_read(place, repo_key(shop)))

    texts = result["texts"]
    assert result["status"] == ""
    assert result["windowTitles"] == ["River · Requests"]
    assert texts.index("First.") < texts.index("Test cards")
    assert "Second." not in texts
    assert "First.\nSecond." not in texts
    assert "Free" not in texts


@pytest.mark.integration
def test_an_open_conversation_shows_three_story_paragraphs(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    place.guardian("River")
    shop = place.project("shop")
    launch = place.launch("river", "Requests", shop)
    paragraphs = ["First paragraph.", "Second paragraph.", "Third paragraph."]
    publish_launch(place.home, replace(launch, story="\n\n".join(paragraphs), story_at=time.time()))
    selection = "guardian:river"
    chat = f"chat:{launch.session_id}:{launch.conversation_id}"
    result = opened(tmp_path, stored=json.dumps({"key": "k", "selection": selection}), answer=browser_read(place, selection), click=(f"window/{chat}",))

    assert result["detailTitle"] is None
    assert result["storyParagraphs"] == [["opens-body", paragraph] for paragraph in paragraphs[1:]]
    assert ["span", "story-first", paragraphs[0]] in result["inlineNodes"]


def two_stories(tmp_path: Path, *, apart: float = 60) -> tuple[DashboardHome, str, list[str], dict]:
    # A project with two windows: the first has told its story, the second has not yet.
    place = DashboardHome(tmp_path)
    place.guardian("River")
    shop = place.project("shop")
    windows = [place.launch("river", "Requests", shop), place.launch("river", "Receipts", shop, pid=os.getppid())]
    now = time.time()
    publish_launch(place.home, replace(windows[0], story="Told first.", story_at=now - apart))
    uids = [f"chat:{window.session_id}:{window.conversation_id}" for window in windows]
    kept = json.dumps({"key": "k", "by": "project", "selection": f"project:{repo_key(shop)}"})
    before = browser_read(place, repo_key(shop))
    publish_launch(place.home, replace(windows[1], story="Told later.", story_at=now))
    return place, kept, uids, {"answer": before, "then": browser_read(place, repo_key(shop))}


@pytest.mark.integration
def test_single_line_stories_have_no_open_button(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    _, kept, _, readings = two_stories(tmp_path)
    result = opened(tmp_path, stored=kept, **readings)
    assert {"Told first.", "Told later."} <= set(result["texts"])
    assert sum(tag == "div" and style == "story-head opens-head" for tag, style, _ in result["inlineNodes"]) == 2
    assert not any(tag == "button" and style == "story-toggle" for tag, style, _ in result["inlineNodes"])


@pytest.mark.integration
@pytest.mark.parametrize("has_windows", [True, False])
def test_guardian_shows_each_full_window_once_and_labels_its_accounts(tmp_path: Path, has_windows: bool) -> None:
    place = DashboardHome(tmp_path)
    place.guardian("River")
    shop, blog = place.project("shop"), place.project("blog")
    click: tuple[str, ...] = ()
    if has_windows:
        first = place.launch("river", "Requests", shop, blog)
        place.launch("river", "Receipts", pid=os.getppid(), account="claude-b")
        publish_launch(place.home, replace(first, story="First line.\nSecond line.\nThird line.", story_at=time.time()))
        click = (f"window/chat:{first.session_id}:{first.conversation_id}",)
    place.run("cards-1", "river", shop, "Test cards")
    selection = "guardian:river"
    browser = opened(tmp_path, stored=json.dumps({"key": "k", "selection": selection}), answer=browser_read(place, selection), click=click)
    assert ("No open window." in browser["texts"]) is not has_windows
    assert "Nothing needs you · no letters" in browser["texts"]
    if has_windows:
        assert {name for links in browser["windowProjects"] for name in links} == {"shop", "blog"}
        assert "Second line.\nThird line." in browser["texts"]
        assert set(browser["windowTitles"]) == {"River · Requests", "River · Receipts"}
    assert browser["workerRows"] == [["div", 1, "codex-a"]]
    assert browser["overseers"] == ([["overseer", "claude-a"], ["overseer", "claude-b"]] if has_windows else [])


@pytest.mark.integration
def test_the_browser_heading_of_now_counts_only_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    place, kept, _, _ = two_stories(tmp_path)
    place.run("cards-1", "river", tmp_path / "shop", "Test cards")
    selection = json.loads(kept)["selection"]
    address = selection.removeprefix("project:")

    texts = opened(tmp_path, stored=kept, answer=browser_read(place, address))["texts"]

    stories = {"Told first.", "Told later."}
    assert stories <= set(texts)
    assert texts[texts.index("Now") + 1] == "1 running"


@pytest.mark.integration
def test_both_views_show_pinned_by_name_then_the_rest_with_files(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop", "Spring shop")
    pack = artifact(shop, "Winter evidence", pinned=True, description="Test results", tags=["review"])
    attach_pack(shop, GOAL, pack)
    (pack / "note.txt").write_bytes(b"x" * 2048)
    artifact(shop, "Summer evidence", identifier="20260502-100200-a002", pinned=True)
    artifact(shop, "Autumn evidence", identifier="20260503-100200-a003")
    address = f"{repo_key(shop)}/artifacts"
    selection = f"project:{address}"
    reading = browser_read(place, address)
    assert [row["title"] for row in reading["display"]["artifacts"]["rows"]] == ["Summer evidence", "Winter evidence", "Autumn evidence"]
    kept = json.dumps({"key": "k", "selection": selection})
    initial = opened(tmp_path, answer=reading, stored=kept)
    assert initial["detailTitle"] is None
    assert "note.txt" not in initial["texts"]
    result = opened(tmp_path, answer=reading, stored=kept, click=(f"pack:{address}/{PACK}",))
    assert result["preview"] == "Winter evidence"
    assert all(word in result["texts"] for word in ("note.txt", "Test results", "2 KB"))
    assert "Spring shop" in result["texts"]
    assert any("Used by" in word for word in result["texts"])
    assert any("review" in word for word in result["texts"])
    assert result["fileRows"] == ["file-button"]
    assert not any(path.startswith("/dashboard/file") for path, _ in result["requests"])

    goal = f"{repo_key(shop)}/goals/goal:{GOAL}"
    linked = opened(
        tmp_path,
        answer=reading,
        stored=kept,
        click=(f"pack:{address}/{PACK}",),
        detailAnswer=browser_read(place, goal),
        findSteps=[("open", f"artifact-user:{goal}"), ("settle-history", ""), ("back", None)],
    )["findResults"]
    assert linked[0]["preview"] == "Spring shop"
    assert (linked[-1]["selection"], linked[-1]["preview"]) == (selection, "Winter evidence")


@pytest.mark.integration
@pytest.mark.parametrize("owner", ["shop", "River"])
def test_words_and_tags_find_the_packs_in_the_browser(tmp_path: Path, owner: str) -> None:
    place = DashboardHome(tmp_path)
    ids = [PACK, "20260502-100200-a002", "20260503-100200-a003"]
    titles = ["Apple notes", "Pear notes", "Заметки CAFE\u0301"]
    if owner == "shop":
        folder = place.project("shop")
        address = f"{repo_key(folder)}/artifacts"
        selection = "project:" + address
        docs = folder / ".legion/docs"
    else:
        place.guardian(owner)
        selection = address = "guardian:river/artifacts"
        docs = place.home / ".legion/guardians/river/docs"
    fields = [
        {"description": "Kitchen trial", "tags": ["Research"], "pinned": True},
        {"description": "Orchard trial", "tags": ["review"]},
        {"description": "Kitchen trial, THÉ", "tags": ["field-research", "café"]},
    ]
    for identifier, title, extra in zip(ids, titles, fields, strict=True):
        write_json(docs / identifier / "index.json", {"title": title, **extra})
    cases = [
        ("NOTES", [0, 1]),
        ("trial\u00a0#RE", [0, 1]),
        ("notes  kitchen #res", [0]),
        ("#res", [0]),
        ("#cafe\u0301", [2]),
        ("CAFÉ", [2]),
        ("cafe\u0301", [2]),
        ("the\u0301", [2]),
        ("ЗАМЕТКИ", [2]),
        ("FIELD", []),
        ("research", []),
        ("#", [0, 1, 2]),
    ]
    kept = json.dumps({"key": "k", "selection": selection})
    reading = browser_read(place, address)
    steps = [("query", query) for query, _ in cases] + [("tag", "#Research")]
    results = opened(tmp_path, answer=reading, stored=kept, findSteps=steps)["findResults"]
    assert [result["query"] for result in results] == [query for query, _ in cases] + ["#Research"]
    assert [result["packs"] for result in results] == [[ids[i] for i in matches] for _, matches in cases] + [[ids[0]]]
    assert all(result["requests"] == 0 and result["opened"] is None for result in results)


@pytest.mark.integration
@pytest.mark.parametrize("page", ["goals", "history"])
def test_a_pack_opens_from_its_work_item(tmp_path: Path, page: str) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop", "Shop work" if page == "goals" else "", "Payment" if page == "goals" else "")
    pack_folder = artifact(shop, description="Saved measurements")
    if page == "goals":
        attach_pack(shop, GOAL, pack_folder)
        milestones = shop / f".legion/state/goals/{GOAL}/milestones"
        for n in range(40):
            dropped = f"20260502-100000-b{n:03d}"
            write_json(milestones / dropped / "milestone.json", item(dropped, f"Old idea {n}", "dropped", goalId=GOAL))
    else:
        archive_work(shop, "goal", GOAL, artifacts=(pack_folder.name,))
    key = repo_key(shop)
    shelf = f"project:{key}/artifacts"
    work = f"project:{key}/{page}"
    reading = browser_read(place, f"{key}/{page}")
    row = "goal:" + GOAL
    if page == "history":
        [entry] = history_rows(reading)
        row = entry["id"]
    pack = f"{key}/artifacts/{PACK}"
    steps: list[tuple[str, object]] = [("query", "unmatched"), ("open", work), ("open", row)]
    if page == "goals":
        steps.append(("refresh", browser_read(place, f"{key}/goals/goal:{GOAL}")))
    else:
        steps.insert(2, ("open", "filter:all"))
    result = opened(
        tmp_path,
        stored=json.dumps({"key": "k", "selection": shelf}),
        answer=reading,
        findSteps=[*steps, ("open", f"work-pack:{pack}"), ("open", "close-preview")],
    )
    assert result["findResults"][0]["packs"] == []
    texts = result["texts"]
    heading = next(index for index in range(len(texts) - 1) if texts[index : index + 2] == ["Artifacts", "Evidence"])
    if page == "goals":
        assert "Old idea 39" not in texts
        assert texts.index("Close-out") < heading
    assert result["findResults"][-2]["preview"] == "Evidence"
    assert result["findResults"][-1]["query"] == ""
    assert result["findResults"][-1]["selection"] == json.loads(result["stored"][TAB])["selection"] == shelf
    assert result["preview"] is None


@pytest.mark.integration
def test_search_keeps_its_caret_and_composition_during_refresh(tmp_path: Path) -> None:
    place, source, address, _, steps = artifact_page(tmp_path)
    reading = browser_read(place, address)
    write_json(source.parent / "index.json", {"title": "Поиск"})
    updated = browser_read(place, address)
    actions = [("query", ""), ("compose", None), ("query", "по"), ("caret", 1), ("refresh", updated), ("commit", "поиск")]
    result = opened(tmp_path, answer=reading, stored=steps["stored"], findSteps=actions)["findResults"]
    assert result[4]["sameInput"]
    assert result[4]["query"] == "по"
    assert result[4]["caret"] == 1
    assert result[4]["packs"] == [PACK]
    assert result[5]["sameInput"]
    assert result[5]["query"] == "поиск"
    assert result[5]["packs"] == [PACK]
    assert result[5]["focus"] == "pack-search"


@pytest.mark.integration
def test_a_refresh_keeps_the_search_focus_and_the_open_pack(tmp_path: Path) -> None:
    place, source, address, _, steps = artifact_page(tmp_path)
    index = source.parent / "index.json"
    other = "20260502-100200-a002"
    write_json(index, {"title": "Evidence", "tags": ["review"]})
    write_json(index.parent.parent / other / "index.json", {"title": "Another pack", "tags": ["review"]})
    reading = browser_read(place, address)
    write_json(index, {"title": "Evidence updated", "tags": ["review"]})
    updated = browser_read(place, address)
    write_json(index, {"title": "Evidence kept open"})
    unmatched = browser_read(place, address)
    pack = f"pack:{address}/{PACK}"
    actions = [("query", "#rev"), ("focus", pack), ("refresh", updated), ("open", pack), ("refresh", unmatched), ("open", "close-preview")]
    result = opened(tmp_path, answer=reading, stored=steps["stored"], findSteps=actions)["findResults"]
    assert result[2]["query"] == "#rev"
    assert result[2]["focus"] == pack
    assert result[4]["packs"] == [other]
    assert result[4]["opened"] == pack
    assert result[5]["packs"] == [other]
    assert result[5]["requests"] == 0
    assert result[3]["preview"] == "Evidence updated"
    assert result[4]["preview"] == "Evidence kept open"
    assert result[5]["preview"] is None


def artifact_page(tmp_path: Path) -> tuple[DashboardHome, Path, str, str, dict]:
    place = DashboardHome(tmp_path)
    shop = place.project("shop")
    source = artifact(shop) / ARTIFACT_NAME
    source.write_bytes(b"# Opened fixture")
    address = f"{repo_key(shop)}/artifacts"
    file = f"{address}/{PACK}/{ARTIFACT_NAME}"
    kept = json.dumps({"key": "k", "selection": f"project:{address}"})
    return place, source, address, file, {"stored": kept, "click": (f"pack:{address}/{PACK}", f"detail:file:{file}")}


@pytest.mark.integration
def test_search_keeps_the_open_file_and_pinned_filter_closes_it(tmp_path: Path) -> None:
    place, source, address, file, steps = artifact_page(tmp_path)
    other = "20260501-100200-b002"
    write_json(source.parent.parent / other / "index.json", {"title": "Later", "pinned": True})
    result = opened(tmp_path, answer=browser_read(place, address), findSteps=[("query", "Later")], **steps)
    assert result["preview"] == "Evidence"
    assert result["findResults"][0]["packs"] == [other]
    assert json.loads(result["stored"][TAB])["place"] == file
    result = opened(tmp_path, answer=browser_read(place, address), findSteps=[("open", "filter:pinned")], **steps)
    assert result["preview"] is None
    assert json.loads(result["stored"][TAB]).get("place") is None


@pytest.mark.integration
def test_the_selected_file_button_closes_just_that_file(tmp_path: Path) -> None:
    place, _, address, file, steps = artifact_page(tmp_path)
    button = f"detail:file:{file}"
    result = opened(tmp_path, answer=browser_read(place, address), stored=steps["stored"], click=(*steps["click"], button))
    assert result["selectedFile"] is None
    assert result["preview"] == "Evidence"
    assert result["focused"] == button
    assert json.loads(result["stored"][TAB])["place"] == f"{address}/{PACK}"


@pytest.mark.integration
def test_pinned_filter_and_open_file_survive_reload(tmp_path: Path) -> None:
    place, source, address, file, steps = artifact_page(tmp_path)
    write_json(source.parent / "index.json", {"title": "Evidence", "pinned": True})
    other = "20260501-100200-b002"
    write_json(source.parent.parent / other / "index.json", {"title": "Later"})
    reading = browser_read(place, address)
    before = opened(tmp_path, answer=reading, findSteps=[("open", "filter:pinned")], **steps)
    after = opened(
        tmp_path,
        answer=reading,
        stored=before["stored"][TAB],
        historyEntries=before["historyEntries"],
        findSteps=[("settle-history", ""), ("back", ""), ("forward", ""), ("back", "")],
    )
    restored, *traversals = after["findResults"]
    assert (restored["packs"], restored["file"], restored["historyIndex"]) == ([PACK], file, 2)
    assert after["historyEntries"] == before["historyEntries"]
    assert [(step["historyIndex"], step["preview"]) for step in traversals] == [(1, None), (1, None), (0, None)]
    assert all(step["listFilter"] == "pinned" for step in traversals)


@pytest.mark.integration
@pytest.mark.parametrize("switch", ["open", "open-after-close"])
def test_one_back_closes_the_next_preview(tmp_path: Path, switch: str) -> None:
    place, source, address, _, steps = artifact_page(tmp_path)
    other = "20260501-100200-b002"
    write_json(source.parent.parent / other / "index.json", {"title": "Later"})
    result = opened(
        tmp_path,
        answer=browser_read(place, address),
        findSteps=[(switch, f"pack:{address}/{other}"), ("settle-history", ""), ("back", "")],
        **steps,
    )
    _, replaced, back = result["findResults"]
    assert (replaced["preview"], replaced["historyIndex"]) == ("Later", 2)
    assert (back["preview"], back["historyIndex"]) == (None, 1)


@pytest.mark.integration
def test_pin_moves_the_row_with_its_file_open(tmp_path: Path) -> None:
    place, source, address, file, steps = artifact_page(tmp_path)
    other = "20260501-100200-b002"
    write_json(source.parent.parent / other / "index.json", {"title": "Later", "pinned": True})
    before = browser_read(place, address)
    write_json(source.parent / "index.json", {"title": "Evidence", "pinned": True})
    after = browser_read(place, address)
    result = opened(tmp_path, answer=before, pinAnswer=after, findSteps=[("pin", f"pin:{address}/{PACK}")], **steps)
    assert result["findResults"][0]["packs"] == [PACK, other]
    assert result["preview"] == "Evidence"
    assert result["selectedFile"] == "detail:file:" + file
    assert len([url for url, _ in result["requests"] if url.startswith("/dashboard/file?")]) == 1


@pytest.mark.integration
@pytest.mark.parametrize(("saved", "keyboard"), [(True, True), (False, False), (True, False)])
def test_the_star_says_its_name_and_state_and_keeps_focus(tmp_path: Path, saved: bool, keyboard: bool) -> None:
    place, source, address, _, steps = artifact_page(tmp_path)
    other = "20260501-100200-b002"
    write_json(source.parent.parent / other / "index.json", {"title": "Later", "pinned": True})
    before = browser_read(place, address)
    write_json(source.parent / "index.json", {"title": "Evidence", "pinned": True})
    after = browser_read(place, address)
    pack = f"{address}/{PACK}"
    star = f"pin:{pack}"
    result = opened(
        tmp_path,
        answer=before,
        stored=steps["stored"],
        pin=star,
        pinDetail=0 if keyboard else 1,
        pinAnswer=after if saved else None,
        secondPin=f"pin:{address}/{other}" if saved and not keyboard else None,
    )
    assert result["stars"][:2] == [["button", "Pin Later", "true", "div"], ["button", "Pin Evidence", "false", "div"]]
    route = "/dashboard/pin"
    body = json.dumps({"place": pack, "pinned": True}, separators=(",", ":"))
    assert result["pinRequests"] == [[route, "POST", "same-origin", body]]
    assert result["pinScrolls"] == ([[star, {"block": "nearest"}]] if keyboard else [])
    assert [route, "Bearer k"] in result["requests"]
    if saved:
        assert result["stars"][2] == ["button", "Pin Evidence", "true", "div"]
        assert result["focused"] == star
        assert result["opened"] is None
    else:
        assert result["notice"] == "The pin could not be saved. Try again."


@pytest.mark.integration
@pytest.mark.parametrize(("name", "tag", "mime"), [("sample.png", "img", "image/png"), ("sample.html", "iframe", "application/json"), ("sample.svg", "img", "application/json")])
def test_nothing_is_fetched_before_a_file_is_opened(tmp_path: Path, name: str, tag: str, mime: str) -> None:
    place, source, address, _, steps = artifact_page(tmp_path)
    source.rename(source.with_name(name))
    answer = browser_read(place, address)
    pack = steps["click"][0]
    result = opened(tmp_path, answer=answer, stored=steps["stored"], click=(pack,))
    assert not any(path.startswith("/dashboard/file") for path, _ in result["requests"])
    assert result["media"] == []
    file = f"{address}/{PACK}/{name}"
    box = "dt-" + "a" * 64
    result = opened(tmp_path, hash="#" + urlencode({"code": "fresh", "place": file}), answer=answer, media=mime, box=box if mime == "application/json" else None)
    assert result["requests"][1] == ["/dashboard/view?" + urlencode({"place": address}), "Bearer new-key"]
    assert ["/dashboard/file?" + urlencode({"place": file}), "Bearer new-key"] in result["requests"]
    assert result["preview"] == "Evidence"
    assert result["selectedFile"] == "detail:file:" + file
    [node] = result["media"]
    assert node["tag"] == tag
    if tag == "iframe":
        assert node["src"] == "/dashboard/box?page=" + box
        assert node["attributes"]["sandbox"] == "allow-scripts"
        reloaded = opened(tmp_path, stored=result["stored"][TAB], answer=answer, box=box)
        assert reloaded["preview"] == "Evidence"
        assert reloaded["selectedFile"] is None
        assert reloaded["fileRows"] == ["file-button"]
        assert not any(path.startswith("/dashboard/file") for path, _ in reloaded["requests"])
    elif name.endswith(".svg"):
        assert node["src"] == "/dashboard/box?page=" + box
    else:
        assert node["src"].startswith("blob:")
        reloaded = opened(tmp_path, stored=result["stored"][TAB], answer=answer, media=mime)
        assert reloaded["selectedFile"] == "detail:file:" + file
        assert ["/dashboard/file?" + urlencode({"place": file}), "Bearer new-key"] in reloaded["requests"]


@pytest.mark.integration
@pytest.mark.parametrize(("tag", "ending", "mime"), [("audio", "mp3", "audio/mpeg"), ("video", "mp4", "video/mp4")])
def test_players_wait_for_play_and_survive_a_redraw(tmp_path: Path, tag: str, ending: str, mime: str) -> None:
    place, source, address, _, steps = artifact_page(tmp_path)
    name = "sample." + ending
    source.rename(source.with_name(name))
    before = browser_read(place, address)
    after = {**before, "display": {**before["display"], "known": False}}
    file = f"{address}/{PACK}/{name}"
    clicks = (steps["click"][0], f"detail:file:{file}")
    result = opened(tmp_path, answer=before, stored=steps["stored"], click=clicks, then=after, media=mime, closeMedia=True)
    assert result["requests"].count(["/dashboard/file?" + urlencode({"place": file}), "Bearer k"]) == 1
    [node] = result["media"]
    assert node["tag"] == tag
    assert node["controls"]
    assert not node["autoplay"]
    assert node["src"].startswith("blob:")
    assert result["released"] == [node["src"]]


@pytest.mark.integration
@pytest.mark.parametrize("opening", ["row", "file link"])
def test_the_browser_opens_a_committed_document_in_its_folder(tmp_path: Path, opening: str) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop")
    document_git(shop, "init", "-q")
    commit_document(shop, "docs/design/samples/Fixture #1.txt", "Fixture from Git")
    commit_document(shop, "docs/README.md", "Root document")
    address = f"{repo_key(shop)}/documents"
    folder, file = "document:folder:design", f"{address}/design/samples/Fixture #1.txt"
    answer = browser_read(place, address)
    kept = json.dumps({"key": "k", "selection": f"project:{address}"})
    if opening == "file link":
        result = opened(tmp_path, answer=answer, hash="#" + urlencode({"code": "fresh", "place": file}))
        assert ["/dashboard/view?" + urlencode({"place": address}), "Bearer new-key"] in result["requests"]
        key = "new-key"
    else:
        phone = opened(tmp_path, answer=answer, stored=kept, click=("document:file-text:README.md",), viewport=390)
        assert phone["preview"] == "README.md"
        assert phone["selectedFile"] is None
        assert not any(path.startswith("/dashboard/file") for path, _ in phone["requests"])
        (shop / ".git/HEAD").write_text("ref: refs/heads/missing\n", encoding="ascii")
        failed = browser_read(place, address)
        search = [("query", "SAMPLES absent"), ("query", "SAMPLES fixture")]
        opened_folder = opened(tmp_path, answer=answer, stored=kept, click=(folder,), findSteps=search)
        assert [step["documents"] for step in opened_folder["findResults"]] == [[], [folder]]
        assert [step["requests"] for step in opened_folder["findResults"]] == [0, 0]
        assert opened_folder["preview"] == "design"
        assert not any(path.startswith("/dashboard/file") for path, _ in opened_folder["requests"])
        reloaded_folder = opened(tmp_path, answer=answer, stored=opened_folder["stored"][TAB])
        assert reloaded_folder["preview"] == "design"
        assert reloaded_folder["selectedFile"] is None
        result = opened(tmp_path, answer=answer, stored=kept, click=(folder, "folder:samples/", f"detail:file:{file}"), findSteps=[("refresh", failed)])
        assert result["findResults"][0]["opened"] == folder
        key = "k"
    assert result["preview"] == "design"
    assert result["selectedFile"] == f"detail:file:{file}"
    assert result["requests"].count(["/dashboard/file?" + urlencode({"place": file}), f"Bearer {key}"]) == 1
    assert "Opened fixture" in result["texts"]
    reloaded_file = opened(tmp_path, answer=answer, stored=result["stored"][TAB])
    assert reloaded_file["preview"] == "design"
    assert reloaded_file["selectedFile"] == f"detail:file:{file}"
    assert "Opened fixture" in reloaded_file["texts"]


@pytest.mark.integration
def test_an_open_file_is_fetched_again_only_after_a_change(tmp_path: Path) -> None:
    place, source, address, file, steps = artifact_page(tmp_path)
    before = browser_read(place, address)
    source.write_bytes(b"# New fixture with a different size")
    after = browser_read(place, address)
    unchanged = {**before, "display": {**before["display"], "known": False}}
    result = opened(tmp_path, answer=before, then=unchanged, after=after, fileRefresh=True, **steps)
    assert result["requests"].count(["/dashboard/file?" + urlencode({"place": file}), "Bearer k"]) == 2
    assert result["detailsKept"]
    assert not result["loadingAgain"]
    assert "Updated fixture" in result["texts"]
    assert result["scroll"] == 910


@pytest.mark.integration
def test_failed_refresh_keeps_the_file_and_retries_on_an_unchanged_reading(tmp_path: Path) -> None:
    place, source, address, file, steps = artifact_page(tmp_path)
    before = browser_read(place, address)
    source.write_bytes(b"# New fixture with a different size")
    after = browser_read(place, address)
    result = opened(tmp_path, answer=before, after=after, fileRefresh=True, failRefresh=True, **steps)
    assert "Opened fixture" in result["texts"]
    assert result["fileTextAfterFailure"] == ""
    assert result["scrollAfterFailure"] == 910
    assert result["requests"].count(["/dashboard/file?" + urlencode({"place": file}), "Bearer k"]) == 3
    assert "Updated fixture" in result["texts"]
    assert result["scroll"] == 910


@pytest.mark.integration
def test_a_file_that_grows_too_big_replaces_the_old_preview(tmp_path: Path) -> None:
    place, source, address, file, steps = artifact_page(tmp_path)
    before = browser_read(place, address)
    source.write_bytes(b"x" * (256 * 1024 + 1))
    grown = browser_read(place, address)
    problem = "This text is too large to show here."
    result = opened(tmp_path, answer=before, findSteps=[("refresh", grown), ("refresh", grown)], fileProblem=problem, **steps)
    assert result["fileProblem"] == problem
    assert result["requests"].count(["/dashboard/file?" + urlencode({"place": file}), "Bearer k"]) == 2


@pytest.mark.integration
def test_a_late_file_reply_is_dropped(tmp_path: Path) -> None:
    place, source, address, _, steps = artifact_page(tmp_path)
    source.with_name("next.txt").write_text("Next fixture", encoding="utf-8")
    next_file = f"detail:file:{address}/{PACK}/next.txt"
    result = opened(tmp_path, answer=browser_read(place, address), holdFile=True, findSteps=[("open", next_file)], **steps)
    assert result["preview"] == "Evidence"
    assert result["selectedFile"] == next_file
    assert "Next fixture" in result["texts"]
    assert "Opened fixture" not in result["texts"]


@pytest.mark.integration
def test_a_removed_file_closes_only_its_preview(tmp_path: Path) -> None:
    place, source, address, _, steps = artifact_page(tmp_path)
    before = browser_read(place, address)
    source.unlink()
    result = opened(tmp_path, answer=before, then=browser_read(place, address), **steps)
    assert result["preview"] == "Evidence"
    assert result["selectedFile"] is None
    assert result["notice"] == f'"{ARTIFACT_NAME}" is no longer shown.'


@pytest.mark.integration
def test_a_removed_artifact_closes_its_inline_preview(tmp_path: Path) -> None:
    place, source, address, _, steps = artifact_page(tmp_path)
    before = browser_read(place, address)
    shutil.rmtree(source.parent)
    result = opened(tmp_path, answer=before, findSteps=[("open", "large-view"), ("refresh", browser_read(place, address))], **steps)
    assert [step["large"] for step in result["findResults"]] == [True, False]
    assert result["preview"] is None
    assert json.loads(result["stored"][TAB]).get("place") is None


@pytest.mark.integration
def test_a_failed_artifact_listing_keeps_the_open_file(tmp_path: Path) -> None:
    place, _, address, _, steps = artifact_page(tmp_path)
    before = browser_read(place, address)
    failed = browser_read(place, address)
    failed["display"]["artifacts"].update(rows=[], read_failed=True, problems=[{"message": "Fixture failure"}])
    result = opened(tmp_path, answer=before, then=failed, **steps)
    assert result["preview"] == "Evidence"
    assert result["selectedFile"] == steps["click"][1]
    assert result["notice"] == ""
    assert sum(url.startswith("/dashboard/file?") for url, _ in result["requests"]) == 1


@pytest.mark.integration
def test_close_preview_closes_a_file_when_its_parent_pack_cannot_be_read(tmp_path: Path) -> None:
    place, source, address, _, steps = artifact_page(tmp_path)
    before = browser_read(place, address)
    (source.parent / "index.json").write_text("{", encoding="utf-8")
    result = opened(tmp_path, answer=before, findSteps=[("refresh", browser_read(place, address)), ("open", "close-preview")], **steps)
    assert result["preview"] is None
    assert result["selectedFile"] is None


@pytest.mark.integration
def test_a_goal_link_opens_the_detail(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop", "Spring shop")
    address = f"{repo_key(shop)}/goals/goal:{GOAL}"
    result = opened(tmp_path, hash="#" + urlencode({"code": "fresh", "place": address}), answer=browser_read(place, address))
    assert result["preview"] == "Spring shop"


@pytest.mark.integration
def test_a_phone_milestone_reads_like_its_goal(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop", "Spring shop", "Payment")
    folder = shop / ".legion/state/goals" / GOAL / "milestones" / MILESTONE
    write_tasks(folder, GOAL, MILESTONE, [("1", "Card form", "active", None)])
    address = f"{repo_key(shop)}/goals/milestone:{GOAL}/{MILESTONE}"
    reading = browser_read(place, address)
    result = opened(tmp_path, hash="#" + urlencode({"code": "fresh", "place": address}), answer=reading, viewport=390)
    assert result["preview"] == "Payment"
    assert "Milestone · in work · 0 of 1 task" in result["texts"]
    assert [name for _, _, name in result["goalParts"] if name] == ["Card form", "Rethink", "Simplify", "Judge", "Reflect", "Close-out"]
    assert "Part of the goal" in result["texts"]


@pytest.mark.parametrize("back", ["arrow", "browser"])
@pytest.mark.integration
def test_phone_back_from_the_parent_goal_restores_the_milestone(tmp_path: Path, back: str) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop", "Spring shop", "Payment")
    milestone = f"{repo_key(shop)}/goals/milestone:{GOAL}/{MILESTONE}"
    goal = f"{repo_key(shop)}/goals/goal:{GOAL}"
    reading = browser_read(place, milestone)
    steps = [
        ("scroll-preview", 120),
        ("open", "part-of-goal"),
        ("refresh", browser_read(place, goal)),
        ("open", "menu") if back == "arrow" else ("back", ""),
        ("refresh", reading),
    ]
    results = opened(tmp_path, hash="#" + urlencode({"code": "fresh", "place": milestone}), answer=reading, viewport=390, findSteps=steps)["findResults"]
    assert results[2]["preview"] == "Spring shop"
    assert results[-1]["preview"] == "Payment"
    assert results[-1]["previewScroll"] == 120


@pytest.mark.integration
def test_a_task_link_stays_in_its_goal_after_the_milestone_finishes(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop", "Spring shop", "Payment")
    folder = shop / ".legion/state/goals" / GOAL / "milestones" / MILESTONE
    task = f"task:{GOAL}/{MILESTONE}/1"
    address = f"{repo_key(shop)}/goals/{task}"
    write_tasks(folder, GOAL, MILESTONE, [("1", "Card form", "active", None)])
    before = browser_read(place, address)
    write_tasks(folder, GOAL, MILESTONE, [("1", "Card form", "done", None)])
    write_json(folder / "milestone.json", item(MILESTONE, "Payment", "done", goalId=GOAL))
    result = opened(
        tmp_path,
        hash="#" + urlencode({"code": "fresh", "place": address}),
        answer=before,
        findSteps=[("refresh", browser_read(place, address))],
    )
    assert result["preview"] == "Spring shop"
    assert result["opened"] == f"goal:{GOAL}"
    assert [name for key, _, name in result["goalParts"] if key == f"goal-preview:{task}"] == ["Card form"]
    assert result["notice"] == ""


@pytest.mark.integration
def test_html_frame_is_only_reloaded_when_the_file_changes(tmp_path: Path) -> None:
    place, source, address, _, steps = artifact_page(tmp_path)
    html = source.rename(source.with_suffix(".html"))
    file = f"{address}/{PACK}/{html.name}"
    before = browser_read(place, address)
    (html.parent / "Another file.txt").write_text("A new neighbour", encoding="utf-8")
    neighbour = browser_read(place, address)
    html.write_text("<p>A new version</p>", encoding="utf-8")
    after = browser_read(place, address)
    result = opened(
        tmp_path,
        answer=before,
        stored=steps["stored"],
        box="dt-" + "a" * 64,
        click=(steps["click"][0], f"detail:file:{file}"),
        findSteps=[
            ("open", "large-view"),
            ("refresh", neighbour),
            ("open", "large-view"),
            ("refresh", neighbour),
            ("refresh", after),
        ],
    )
    assert [step["large"] for step in result["findResults"]] == [True, True, False, False, False]
    assert all(step["preview"] == "Evidence" and step["file"] == file for step in result["findResults"])
    route = "/dashboard/file?" + urlencode({"place": file})
    assert [path for path, _ in result["requests"] if path == route] == [route, route]
    assert [step["requests"] for step in result["findResults"]] == [0, 1, 0, 1, 2]


@pytest.mark.integration
def test_escape_only_leaves_large_view(tmp_path: Path) -> None:
    place, source, address, _, steps = artifact_page(tmp_path)
    html = source.rename(source.with_suffix(".html"))
    file = f"{address}/{PACK}/{html.name}"
    message = "legion:leave-large-view"
    result = opened(
        tmp_path,
        answer=browser_read(place, address),
        stored=steps["stored"],
        box="dt-" + "a" * 64,
        click=(steps["click"][0], f"detail:file:{file}"),
        findSteps=[
            ("scroll-preview", 135),
            ("key", "Escape"),
            ("open", "large-view"),
            ("key", "ArrowLeft"),
            ("key", "e"),
            ("key", "Escape"),
            ("open", "large-view"),
            ("frame-message", ("wrong", message)),
            ("frame-message", ("file", "wrong")),
            ("frame-message", ("file", message)),
            ("frame-message", ("file", message)),
        ],
    )
    _, normal, entered, arrow, letter, left, _, wrong_window, wrong_message, from_frame, normal_frame = result["findResults"]
    assert all(step["large"] for step in (entered, arrow, letter))
    assert not any(step["prevented"] for step in (normal, arrow, letter))
    assert left["prevented"]
    assert wrong_window["large"]
    assert wrong_message["large"]
    assert all(not step["large"] for step in (normal, left, from_frame, normal_frame))
    assert all(step["preview"] == "Evidence" and step["file"] == file and step["previewScroll"] == 135 for step in (normal, left, from_frame, normal_frame))
    assert left["active"] == "large-view"
    assert from_frame["active"] == "large-view"


@pytest.mark.integration
def test_large_view_returns_to_the_same_list_and_then_closes(tmp_path: Path) -> None:
    place, _, address, file, steps = artifact_page(tmp_path)
    row = steps["click"][0]
    reading = browser_read(place, address)
    result = opened(
        tmp_path,
        answer=reading,
        **steps,
        findSteps=[
            ("query", "Evidence"),
            ("scroll-main", 240),
            ("scroll-preview", 135),
            ("open", "large-view"),
            ("refresh", reading),
            ("scroll-preview", 360),
            ("open", "large-view"),
            ("double-file", f"detail:file:{file}"),
            ("double-file", f"detail:file:{file}"),
            ("double-file", f"detail:file:{file}"),
            ("open", "large-view"),
            ("open", "close-preview"),
        ],
    )
    _, _, _, enter, refresh, _, leave, double_enter, double_leave, enter_again, leave_again, close = result["findResults"]
    assert [step["large"] for step in (enter, refresh, leave, double_enter, double_leave, enter_again, leave_again, close)] == [
        True,
        True,
        False,
        True,
        False,
        True,
        False,
        False,
    ]
    assert enter["largeLabel"] == "Back to the list"
    assert leave["largeLabel"] == "Large view"
    assert all(step["active"] == "large-view" for step in (enter, refresh, leave))
    for step in (leave, double_leave, leave_again):
        assert (step["opened"], step["query"], step["mainScroll"], step["preview"]) == (row, "Evidence", 240, "Evidence")
        assert step["previewScroll"] == 135
    assert close["preview"] is None
    assert close["mainScroll"] == 240


@pytest.mark.integration
@pytest.mark.parametrize(
    ("action", "value", "preview"),
    [
        ("back", "", None),
        ("open", "all", None),
        ("sign-out", "", None),
        ("resize", 390, ARTIFACT_NAME),
    ],
)
def test_leaving_large_view_restores_the_page(tmp_path: Path, action: str, value: str | int, preview: str | None) -> None:
    place, _, address, _, steps = artifact_page(tmp_path)
    reading = browser_read(place, address)
    steps_to_run = [("scroll-main", 240), ("open", "large-view"), ("scroll-main", 0), ("settle-history", ""), (action, value)]
    result = opened(tmp_path, answer=reading, findSteps=steps_to_run, **steps)
    assert result["findResults"][1]["large"]
    last = result["findResults"][-1]
    assert last["large"] is False
    assert last["preview"] == preview
    if action == "resize":
        assert last["active"] == "close-preview"
    if value != "all":
        assert last["mainScroll"] == 240


@pytest.mark.integration
@pytest.mark.parametrize("close", ["filter:new", "close-preview", "row", "all", "back", ""])
def test_preview_tracks_rows_and_closes_on_filter(tmp_path: Path, close: str) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop")
    key = repo_key(shop)
    item_id = "20260501-100200-a001"
    path = shop / ".legion/state/backlog" / f"{item_id}.json"
    write_json(path, item(item_id, "Original idea", "open", origin="owner", reason="Fixture idea"))
    address = f"{key}/backlog"
    selected = f"{address}/{item_id}"
    before = browser_read(place, selected)
    write_json(path, item(item_id, "Updated idea", "open", origin="owner", reason="Fixture idea"))
    after = browser_read(place, selected)
    row = f"backlog:{item_id}"
    steps = [("refresh", after)]
    if close == "back":
        steps += [("open", "filter:older"), ("scroll-main", 240), ("back", "")]
    elif close:
        steps += [("open", row if close == "row" else close)]
        steps += [("settle-history", ""), ("back", "")]
    result = opened(
        tmp_path,
        hash="#" + urlencode({"code": "fresh", "place": selected}),
        answer=before,
        findSteps=steps,
        viewport=500 if close == "back" else 1600,
    )
    assert result["findResults"][0]["opened"] == row
    assert result["findResults"][0]["largeLabel"] is None
    assert result["findResults"][0]["historyIndex"] == 2
    assert result["preview"] == (None if close else "Updated idea")
    assert result["opened"] == (None if close else row)
    assert result["listRows"] == ([] if close in ("filter:new", "all") else [[row, "false" if close else "true"]])
    assert json.loads(result["stored"][TAB]).get("place") == (None if close else selected)
    assert result["notice"] == ""
    assert result["historyIndex"] == (1 if close == "back" else 0 if close else 2)
    assert all(url == "/dashboard" for _, url in result["historyEntries"][1:])
    if close == "back":
        back = result["findResults"][-1]
        assert (back["selection"], back["listFilter"], back["mainScroll"], back["focus"]) == (f"project:{address}", "older", 240, row)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("named", "action"),
    [
        (True, "filter:all"),
        (True, "all"),
        (True, "another item"),
        (False, "filter:all"),
    ],
)
def test_backlog_notice_names_the_missing_item_and_clears(tmp_path: Path, named: bool, action: str) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop")
    address = f"{repo_key(shop)}/backlog"
    missing, other = "20260501-100200-a001", "20260501-100200-a002"
    path = shop / f".legion/state/backlog/{missing}.json"
    write_json(path, item(missing, "Tidy the notes", "open", origin="owner", reason="Fixture idea"))
    write_json(path.with_name(other + ".json"), item(other, "Another idea", "open", origin="owner", reason="Fixture idea"))
    before = browser_read(place, f"{address}/{missing}")
    path.unlink()
    after = browser_read(place, f"{address}/{missing}")
    steps: list[tuple[str, object]] = [("refresh", after)] if named else []
    steps.append(("open", f"backlog:{other}" if action == "another item" else action))
    result = opened(
        tmp_path,
        hash="#" + urlencode({"code": "fresh", "place": f"{address}/{missing}"}),
        answer=before if named else after,
        findSteps=[("settle-history", ""), *steps],
    )
    closed = result["findResults"][-2]
    name = '"Tidy the notes"' if named else "This backlog item"
    assert closed["notice"] == f"{name} is no longer in the Backlog. Look for it in Goals or History."
    assert closed["opened"] is None
    assert result["notice"] == ""


@pytest.mark.integration
def test_a_healthy_backlog_item_opens_when_another_item_is_damaged(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop")
    shelf = repo_key(shop) + "/backlog"
    identifier = "20260501-100200-a001"
    folder = shop / ".legion/state/backlog"
    write_json(folder / f"{identifier}.json", item(identifier, "Tidy the notes", "open", origin="owner", reason="Fixture reason"))
    write_json(folder / "20260501-100200-a002.json", {})
    result = opened(
        tmp_path,
        stored=json.dumps({"key": "k", "selection": f"project:{shelf}"}),
        answer=browser_read(place, shelf),
        findSteps=[("open", f"backlog:{identifier}"), ("refresh", browser_read(place, f"{shelf}/{identifier}"))],
    )
    assert "Why it matters" in result["texts"]


@pytest.mark.integration
def test_both_views_open_the_artifacts_of_a_guardian(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    place.guardian("River")
    place.guardian("Stone")
    other_title = "Other evidence"
    write_json(place.home / ".legion/guardians/stone/docs" / PACK / "index.json", {"title": other_title})
    pack = place.home / ".legion/guardians/river/docs" / PACK
    write_json(pack / "index.json", {"title": "Evidence", "description": "Test results", "tags": ["review"]})
    (pack / ARTIFACT_NAME).write_bytes(b"# Opened fixture")
    owner = "guardian:river"
    address = f"{owner}/artifacts"
    file = f"{address}/{PACK}/{ARTIFACT_NAME}"
    reading = browser_read(place, address)
    assert not reading["display"]["artifacts"]["rows"][0].get("usedBy")
    kept = json.dumps({"key": "k", "selection": owner})
    initial = opened(tmp_path, answer=browser_read(place, owner), stored=kept, click=(address,))
    assert ["/dashboard/view?" + urlencode({"place": address}), "Bearer k"] in initial["requests"]
    assert initial["detailTitle"] is None
    assert ARTIFACT_NAME not in initial["texts"]
    assert not any(path.startswith("/dashboard/file") for path, _ in initial["requests"])
    kept = json.dumps({"key": "k", "selection": address})
    stale = opened(tmp_path, answer=browser_read(place, "guardian:stone/artifacts"), then=reading, stored=kept)
    assert "Evidence" in stale["texts"]
    assert other_title not in stale["texts"]
    opened_pack = opened(tmp_path, answer=reading, stored=kept, click=(f"pack:{address}/{PACK}",))
    assert opened_pack["preview"] == "Evidence"
    assert ARTIFACT_NAME in opened_pack["texts"]
    assert other_title not in opened_pack["texts"]
    assert not any(path.startswith("/dashboard/file") for path, _ in opened_pack["requests"])

    result = opened(tmp_path, answer=reading, stored=kept, click=(f"pack:{address}/{PACK}", f"detail:file:{file}"))
    assert ["/dashboard/file?" + urlencode({"place": file}), "Bearer k"] in result["requests"]
    assert "Opened fixture" in result["texts"]


@pytest.mark.integration
def test_a_guardian_deleted_while_its_pack_is_open_returns_to_all_work(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    place.guardian("River")
    guardian = place.home / ".legion/guardians/river"
    write_json(guardian / "docs" / PACK / "index.json", {"title": "Evidence"})
    address = "guardian:river/artifacts"
    reading = browser_read(place, address)
    shutil.rmtree(guardian)
    browser_read(place, address, status=404)
    result = opened(
        tmp_path,
        answer=reading,
        thenStatus=404,
        after=browser_read(place),
        stored=json.dumps({"key": "k", "selection": address}),
        click=(f"pack:{address}/{PACK}",),
    )
    assert result["detailTitle"] is None
    assert json.loads(result["stored"][TAB])["selection"] == "all"
    assert ["/dashboard/view", "Bearer k"] in result["requests"]


@pytest.mark.integration
@pytest.mark.parametrize("linked", [False, True])
def test_artifacts_distinguish_an_empty_and_unreadable_folder(tmp_path: Path, linked: bool) -> None:
    place = DashboardHome(tmp_path)
    shop = place.project("shop")
    if linked:
        target = tmp_path / "other"
        target.mkdir()
        make_link(shop / ".legion/docs", target)
    address = f"{repo_key(shop)}/artifacts"
    selection = f"project:{address}"
    result = opened(tmp_path, answer=browser_read(place, address), stored=json.dumps({"key": "k", "selection": selection}))
    count = "Not known" if linked else "0"
    assert result["texts"][result["texts"].index("Artifacts") + 1] == count
    message = "The artifacts folder is a link. Use a real folder." if linked else "No artifacts yet."
    assert message in result["texts"]


TOKEN = "lg-" + "a" * 43
WRONG = "This token does not work. Check it or make a new one in Legion."
UNREADABLE = "Cannot read or save tokens. Check service folder permissions."
SIGNED = json.dumps({"key": TOKEN, "by": "project", "selection": "all"})


def token_read(place: DashboardHome, address: str = "") -> dict:
    return browser_read(place, address) | {"token": {"name": "My phone", "right": "read"}}


@pytest.mark.integration
def test_another_address_signs_in_with_a_token(tmp_path: Path) -> None:
    reading = token_read(drawn_home(tmp_path))
    before = opened(tmp_path, outside=True, hash="#code=fresh")
    assert (before["signIn"], before["signedIn"], before["requests"], before["httpWarning"]) == ("", None, [], False)

    result = opened(tmp_path, outside=True, answer=reading, signSteps=[("type", f" {TOKEN} ")])

    assert (result["signIn"], result["signedIn"], result["typed"], result["status"]) == (None, "My phone", "", "")
    assert {bearer for _, bearer in result["requests"]} == {f"Bearer {TOKEN}"}
    assert all(TOKEN not in str(part) for part in (result["historyEntries"], result["local"], result["texts"]))
    assert all(TOKEN not in path for path, _ in result["requests"])
    reloaded = opened(tmp_path, outside=True, answer=reading, stored=result["stored"][TAB])
    assert (reloaded["signIn"], reloaded["signedIn"]) == (None, "My phone")
    # Another tab has its own store, also after this one signed in.
    assert opened(tmp_path, outside=True, local=result["local"])["signIn"] == ""


@pytest.mark.integration
@pytest.mark.parametrize(
    ("text", "error", "asked"),
    [("  ", "Paste a token first.", False), ("lg-wrong", WRONG, True), ("lg-caf\u00e9", WRONG, False)],
)
def test_a_sign_in_without_a_working_token_says_why(tmp_path: Path, text: str, error: str, asked: bool) -> None:
    result = opened(tmp_path, outside=True, refused={"Bearer lg-wrong": 401}, signSteps=[("type", text)])
    assert (result["signIn"], result["signedIn"], result["stored"], bool(result["requests"])) == (error, None, {}, asked)


@pytest.mark.integration
def test_sign_out_forgets_the_token_in_this_tab_only(tmp_path: Path) -> None:
    reading = token_read(drawn_home(tmp_path))
    result = opened(tmp_path, outside=True, answer=reading, stored=SIGNED, signSteps=[("sign-out", "")])
    assert (result["signIn"], result["signedIn"], result["stored"], result["onPage"]) == ("", None, {}, [2, 0])
    assert opened(tmp_path, outside=True, answer=reading, stored=SIGNED)["signedIn"] == "My phone"


@pytest.mark.integration
@pytest.mark.parametrize(("status", "error"), [(401, WRONG), (503, UNREADABLE)])
def test_a_refused_read_clears_the_open_preview_and_drops_a_late_reply(tmp_path: Path, status: int, error: str) -> None:
    place, _, address, _, steps = artifact_page(tmp_path)
    reading = token_read(place, address)
    stored = json.dumps(json.loads(steps["stored"]) | {"key": TOKEN})

    result = opened(tmp_path, outside=True, answer=reading, stored=stored, click=steps["click"], holdFile=True, thenStatus=status, storeHeader="unavailable")

    assert any(path.startswith("/dashboard/file") for path, _ in result["requests"])
    assert (result["signIn"], result["signedIn"], result["preview"], result["opened"], result["onPage"]) == (error, None, None, None, [2, 0])
    assert "Opened fixture" not in result["texts"]
    assert (TAB in result["stored"]) is (status == 503)


@pytest.mark.integration
def test_the_token_kept_through_an_unreadable_store_signs_in_again(tmp_path: Path) -> None:
    reading = token_read(drawn_home(tmp_path))
    down = {"answer": reading, "refused": {f"Bearer {TOKEN}": 503}, "storeHeader": "unavailable"}
    refused = opened(tmp_path, outside=True, stored=SIGNED, **down)
    assert (refused["signIn"], refused["signedIn"]) == (UNREADABLE, None)

    again = opened(tmp_path, outside=True, stored=SIGNED, signSteps=[("repair", ""), ("type", "")], **down)
    assert (again["signIn"], again["signedIn"]) == (None, "My phone")
    reloaded = opened(tmp_path, outside=True, stored=refused["stored"][TAB], answer=reading)
    assert (reloaded["signIn"], reloaded["signedIn"]) == (None, "My phone")


@pytest.mark.integration
def test_a_503_from_another_server_keeps_the_page_and_the_token(tmp_path: Path) -> None:
    place, _, address, _, steps = artifact_page(tmp_path)
    stored = json.dumps(json.loads(steps["stored"]) | {"key": TOKEN})

    result = opened(tmp_path, outside=True, answer=token_read(place, address), stored=stored, click=steps["click"], thenStatus=503)

    assert (result["signIn"], result["signedIn"], result["preview"]) == (None, "My phone", "Evidence")
    assert result["status"] == "Read failed. The dashboard is not up to date. Legion tries again by itself. If this stays, reload the page."
    assert json.loads(result["stored"][TAB])["key"] == TOKEN


@pytest.mark.integration
@pytest.mark.parametrize("failure", [{"service": "gone"}, {"service": 503}], ids=["no network", "proxy 503"])
def test_a_failed_first_view_keeps_the_sign_in_and_the_token(tmp_path: Path, failure: dict) -> None:
    result = opened(tmp_path, outside=True, signSteps=[("type", TOKEN)], **failure)
    assert result["signIn"] == "Read failed. Try again."
    assert (result["signedIn"], result["typed"], result["disabled"]) == (None, "", [False, False])
    assert json.loads(result["stored"][TAB])["key"] == TOKEN
    assert [path for path, _ in result["requests"]].count("/dashboard/view") == 1


@pytest.mark.integration
@pytest.mark.parametrize("ending", ["success", "Sign out", 401])
def test_no_second_token_is_sent_or_left_in_the_field(tmp_path: Path, ending: str | int) -> None:
    other = "lg-" + "b" * 43
    steps = [("type", TOKEN), ("type", other), ("enter", "broken ü"), ("fill", other), ("answer", "")]
    if ending == "Sign out":
        steps += [("fill", other), ("sign-out", "")]
    refused = {f"Bearer {TOKEN}": ending} if ending == 401 else {}

    result = opened(tmp_path, outside=True, answer=token_read(drawn_home(tmp_path)), refused=refused, holdReads=True, signSteps=steps)

    assert {bearer for _, bearer in result["requests"]} == {f"Bearer {TOKEN}"}
    assert (result["typed"], result["disabled"]) == ("", [False, False])
    expected = {"success": (None, "My phone"), "Sign out": ("", None), 401: (WRONG, None)}[ending]
    assert (result["signIn"], result["signedIn"]) == expected
    if ending != "success":
        assert result["keyboard"]


@pytest.mark.integration
def test_the_sign_in_warns_without_https(tmp_path: Path) -> None:
    result = opened(tmp_path, outside=True, plainHttp=True)
    assert (result["signIn"], result["httpWarning"]) == ("", True)
    assert opened(tmp_path, outside=True)["httpWarning"] is False


@pytest.mark.integration
def test_this_computer_opens_as_before_and_only_it_offers_stars(tmp_path: Path) -> None:
    place, _, address, _, steps = artifact_page(tmp_path)
    local = opened(tmp_path, answer=browser_read(place, address), stored=steps["stored"])
    assert (local["signIn"], local["signedIn"], len(local["stars"])) == (None, None, 1)
    stored = json.dumps(json.loads(steps["stored"]) | {"key": TOKEN})
    away = opened(tmp_path, outside=True, answer=token_read(place, address), stored=stored, click=steps["click"])
    assert (away["signedIn"], away["stars"], away["preview"]) == ("My phone", [], "Evidence")


@pytest.mark.integration
def test_dashboard_offers_one_set_of_answers_in_place_without_signing_in_again(tmp_path: Path) -> None:
    home = DashboardHome(tmp_path)
    home.guardian("River")
    launch = home.launch("river", "Requests")
    home.handoff(launch.session_id, "- Merge the form\n  All tests passed.\n  Answers: Done | Not now", "- Read the drawing")
    reading = browser_read(home)
    reading["display"]["answers"] = {}
    question = next(need for need in reading["data"]["needs"] if need["answers"])
    tab = json.dumps({"key": "k", "selection": "all"})
    local = opened(tmp_path, stored=tab, answer=reading, click=("need:" + question["id"],))
    assert [text for tag, _, text in local["inlineNodes"] if tag == "button" and text in {"Done", "Not now"}] == ["Done", "Not now"]
    assert local["texts"].count("Done") == 1
    assert local["answerGroups"] == ["Merge the form"]
    second = next(need for need in reading["data"]["needs"] if not need["answers"])
    first_row, second_row = "need:" + question["id"], "need:" + second["id"]
    switched = opened(tmp_path, stored=tab, answer=reading, findSteps=[("open", first_row), ("open", second_row)])
    assert [step["inlineOpen"] for step in switched["findResults"]] == [[first_row], [second_row]]
    assert "Answer in your Guardian's chat or in a channel that takes orders." in switched["texts"]
    read_only = reading | {"token": {"name": "My phone", "right": "read"}}
    can_answer = reading | {"token": {"name": "My phone", "right": "read and answer"}}
    answered = read_only | {"display": reading["display"] | {"answers": {question["id"]: {"answer": "Done", "state": "taken"}}}}
    click = ("need:" + question["id"],)
    away = opened(tmp_path, stored=SIGNED, answer=answered, outside=True, click=click)
    assert away["texts"].count("✓ Done") == away["texts"].count("River has read it and goes on.") == 1
    assert not any(text.startswith("This token may only read.") for text in away["texts"])
    away = opened(tmp_path, stored=SIGNED, answer=read_only, then=can_answer, outside=True, click=click)
    assert away["answerGroups"] == local["answerGroups"]
    away = opened(tmp_path, stored=SIGNED, answer=can_answer, then=read_only, outside=True, click=click)
    assert away["answerGroups"] == []
    assert away["texts"].count("This token may only read. Answer in your Guardian's chat or in a channel that takes orders.") == 1


@pytest.mark.integration
@pytest.mark.parametrize("outside", [False, True])
@pytest.mark.parametrize(
    ("status", "after", "message"),
    [
        (204, "new", "Sent to River"),
        (204, "closed", "Sent. River reads it when its window is open again."),
        (204, "taken", "River has read it and goes on."),
        (204, "done", "River has read it and goes on."),
        (404, "changed", "The question has changed. Nothing was sent."),
        (404, "reasked", "The question has changed. Nothing was sent."),
        (404, "gone", "This question is no longer there. Nothing was sent."),
        (409, "new", "Another answer was sent first. Nothing more was sent. ✓ Done"),
        (409, "removed", "Another answer was sent first. Nothing more was sent. ✓ Done"),
        ("lost", "new", "Legion does not know yet whether the answer was sent."),
        ("lost", "", "Legion does not know yet whether the answer was sent."),
        ("lost", "reasked", "Legion does not know yet whether the answer was sent."),
        (503, "new", "The answer could not be sent. Try again."),
        (503, "", "The answer could not be sent. Try again."),
        (503, "back", "The answer could not be sent. Try again."),
        (504, "new", "The answer could not be sent. Try again."),
    ],
)
def test_dashboard_shows_the_answer_result(tmp_path: Path, status: int | str, after: str, message: str, outside: bool) -> None:
    home = DashboardHome(tmp_path)
    home.guardian("River")
    launch = home.launch("river", "Requests")
    question = "- Merge the form\n  Answers: Done | Not now"
    home.handoff(launch.session_id, question, days=1 if after == "reasked" else 0)
    reading = browser_read(home)
    reading["display"]["answers"] = {}
    [need] = reading["data"]["needs"]
    identifier = need["id"]
    if after in {"changed", "gone", "removed"}:
        revised = ("- Merge the revised form\n  Answers: Done | Not now",) if after == "changed" else ()
        home.handoff(launch.session_id, *revised)
    elif after == "reasked":
        home.handoff(launch.session_id, question)
    if outside and isinstance(status, int) and 500 <= status < 600:
        message = "Legion does not know yet whether the answer was sent."
    updated = browser_read(home)
    if status != 503 or after == "back":
        updated["display"]["answers"] = {}
    if after in {"new", "closed", "taken", "done"}:
        updated["display"]["answers"] = {identifier: {"answer": "Done", "state": "new" if after == "closed" else after}}
        updated["data"]["needs"][0]["chat_closed"] = after == "closed"

    if outside:
        reading["token"] = updated["token"] = {"name": "My phone", "right": "read and answer"}
    result = opened(
        tmp_path,
        stored=SIGNED if outside else json.dumps({"key": "k", "selection": "all"}),
        outside=outside,
        answer=reading,
        click=("need:" + identifier,),
        pressAnswer=f"detail:answer:{identifier}/1",
        answerAfter=updated,
        answerStatus=status,
        storeHeader="unavailable" if status == 503 and after == "new" else None,
    )
    body = json.dumps({"need": identifier, "answer": 1, "confirmed": need["confirmed"]}, separators=(",", ":"))
    assert result["answerRequest"] == ["/dashboard/answer", "POST", "same-origin", body]
    assert result["disabledAnswers"] == [True] * 2
    assert [path for path, _ in result["requests"]].count("/dashboard/view") == 2
    if status in {409, 503, 504, "lost"} and after == "new":
        assert result["answerNoticeBeforeRead"] == message
        assert result["notice"] == (message if status == 409 else "")
        assert ["span", "said", "✓ Done"] in result["inlineNodes"]
    elif status == 404 and after == "reasked":
        assert "Merge the form" in result["texts"]
        assert ["span", "changed", message] in result["inlineNodes"]
    elif after in {"reasked", "removed"} or (after == "back" and not outside):
        assert result["answerNoticeBeforeRead"] == message
        assert message not in result["notice"]
    elif after in {"gone", "", "back"}:
        assert result["notice"] == message
    else:
        assert any(text == message for _, _, text in result["inlineNodes"])
    if after == "changed":
        assert "Merge the revised form" in result["texts"]
    if status == 204:
        assert ["span", "said", "✓ Done"] in result["inlineNodes"]


@pytest.mark.integration
def test_signing_in_again_does_not_wait_for_an_answer_still_on_its_way(tmp_path: Path) -> None:
    home = DashboardHome(tmp_path)
    home.guardian("River")
    launch = home.launch("river", "Requests")
    home.handoff(launch.session_id, "- Merge the form\n  Answers: Done | Not now")
    reading = browser_read(home)
    reading["token"] = {"name": "My phone", "right": "read and answer"}
    reading["display"]["answers"] = {}
    row = f"need:{reading['data']['needs'][0]['id']}"
    answer = f"detail:answer:{row.removeprefix('need:')}/0"
    assert opened(tmp_path, stored=SIGNED, outside=True, answer=reading, click=(row,), pressAnswer=answer, signBack=TOKEN)["signedBack"]


@pytest.mark.integration
def test_answer_focus_survives_a_refresh(tmp_path: Path) -> None:
    home = DashboardHome(tmp_path)
    home.guardian("River")
    launch = home.launch("river", "Requests")
    home.handoff(launch.session_id, "- First\n  Answers: Done | Not now", "- Second\n  Answers: Yes | No")
    reading = browser_read(home)
    reading["display"]["answers"] = {}
    first, second = [need["id"] for need in reading["data"]["needs"]]
    answer = f"detail:answer:{first}/0"
    updated = browser_read(home)
    updated["display"]["answers"] = {second: {"answer": "Yes", "state": "new"}}
    result = opened(
        tmp_path,
        stored=json.dumps({"key": "k", "selection": "all"}),
        answer=reading,
        click=(f"need:{first}",),
        findSteps=[("focus", answer), ("refresh", updated)],
    )
    assert [step["focus"] for step in result["findResults"]] == [answer, answer]


@pytest.mark.integration
def test_post_unavailable_hides_answer_buttons_in_the_open_row(tmp_path: Path) -> None:
    home = DashboardHome(tmp_path)
    home.guardian("River")
    launch = home.launch("river", "Requests")
    home.handoff(launch.session_id, "- Merge the form\n  Answers: Done | Not now")
    reading = browser_read(home)
    [need] = reading["data"]["needs"]
    tab = json.dumps({"key": "k", "selection": "all"})
    click = ("need:" + need["id"],)
    drawn = opened(tmp_path, stored=tab, answer=reading, click=click)
    assert drawn["texts"].count("Legion cannot read your answers right now.") == 1
    assert "Done" not in drawn["texts"]
    assert drawn["answerGroups"] == []
    resumed = browser_read(home)
    resumed["display"]["answers"] = {need["id"]: {"answer": "Done", "state": "new"}}
    restored = opened(tmp_path, stored=tab, answer=reading, click=click, then=resumed)
    assert ["span", "said", "✓ Done"] in restored["inlineNodes"]


@pytest.mark.integration
def test_a_letter_without_a_request_keeps_the_quiet_line_off_its_pages(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    place.guardian("River")
    shop = place.project("shop")
    place.letter(shop, "Please check the receipt.")
    place.letters[0] = place.letters[0].model_copy(update={"taken_guardian": "river"})
    key = repo_key(shop)
    for selection, address in [("all", ""), (f"project:{key}", key), ("guardian:river", "guardian:river")]:
        reading = browser_read(place, address)
        assert not reading["data"]["needs"]
        browser = opened(tmp_path, stored=json.dumps({"key": "k", "selection": selection}), answer=reading)
        assert "Please check the receipt." in browser["texts"]
        assert "Inbox" in browser["texts"]
        assert "Nothing needs you" not in browser["texts"]


@pytest.mark.integration
def test_read_zero_counts_are_shown_beside_project_pages(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path)
    key = repo_key(place.project("shop"))
    for address, count in ((key, ""), (f"{key}/history", "0")):
        selection = f"project:{address}"
        result = opened(tmp_path, stored=json.dumps({"key": "k", "by": "project", "selection": selection}), answer=browser_read(place, address))
        assert result["status"] == ""
        texts = result["texts"]
        start = texts.index("Goals")
        assert texts[start : texts.index("Guardians")] == ["Goals", "0", "Backlog", "0", "Documents", "Artifacts", "0", "History", *([count] if count else [])]
