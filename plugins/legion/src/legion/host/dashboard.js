"use strict";
const $ = selector => document.querySelector(selector);
const nav = $("nav"), main = $("main"), view = $("#view"), panel = $("dialog"), details = $("#details");
const reopen = "Run legion dashboard again.";
const stale = "The dashboard is not up to date.";
const restarted = "Legion was probably restarted. Open Dashboard in Legion or run legion dashboard.";
const silent = "If Legion was restarted, open Dashboard in Legion or run legion dashboard.";
// The browser gives each tab its own store, so a reload finds the view key and the choice again.
const tabKey = "legion-dashboard-tab";
let key, timer, reading = false, changed = false, attempt = 0;
let by, selection, opened, openedProject, returnTo, data, work, known, display, projectView, historyPage, artifacts, activeFile, roles, guardianRepairs, quietIds, overviewNeeds, overview, workById, previous;
const panelPath = [];
let packQuery = "", packSearch, packCard, packEmpty, packRows = [];
let composingSearch = false, drawPending = false;
let pinFocus;
const limitsInterval = "{limitsInterval}";
const resetCountdown = "{resetCountdown}";
const resetUnits = ["{resetUnits}"];
let quota, quotaTimer, quotaDue = 0, quotaReading = false, quotaFailed = false;

function remember() {
  if (key) try { sessionStorage.setItem(tabKey, JSON.stringify({key, by, selection})); } catch {}
}

function recall() {
  try { return JSON.parse(sessionStorage.getItem(tabKey)); } catch { return null; }
}

function forget() {
  try { sessionStorage.removeItem(tabKey); } catch {}
}

function element(tag, parent, text, style) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (style) node.className = style;
  parent.append(node);
  return node;
}

const textTags = new Set(["a", "blockquote", "br", "code", "em", "h4", "h5", "h6", "hr", "li", "ol", "p", "pre", "s", "span", "strong", "table", "tbody", "td", "th", "thead", "tr", "ul"]);
const syntaxColors = new Set(["key", "text", "number", "word", "comment", "added", "removed"]);

function appendParts(parent, parts) {
  for (const part of parts) {
    if (typeof part === "string") {
      parent.append(part);
      continue;
    }
    if (!Array.isArray(part)) continue;
    const [tag, extra, ...children] = part;
    if (!textTags.has(tag)) continue;
    if (tag === "a" && (typeof extra !== "string" || !/^https?:\/\//i.test(extra))) {
      appendParts(parent, children);
      continue;
    }
    const node = element(tag, parent);
    if (tag === "a") {
      node.href = extra;
      node.target = "_blank";
      node.rel = "noopener noreferrer";
    }
    if (tag === "span" && syntaxColors.has(extra)) node.className = "syntax-" + extra;
    if (tag === "ol" && Number.isInteger(extra)) node.start = extra;
    appendParts(node, children);
  }
}

function formattedText(parent, text) {
  if (text?.parts?.length) appendParts(element("div", parent, null, "formatted-text"), text.parts);
}

function button(parent, id, title, action, style) {
  const node = element("button", parent, title, style);
  node.dataset.id = id;
  node.onclick = action;
  return node;
}

function find(id) {
  return [...document.querySelectorAll("[data-id]")].find(node => node.dataset.id === id);
}

function split(parent, title, value, color, pill = false) {
  const line = element("span", parent, null, "split");
  element(pill ? "b" : "span", line, title);
  if (value) element("span", line, value, (pill ? "pill " : "state ") + color);
  return line;
}

function count(n, noun) {
  return n + " " + noun + (n === 1 ? "" : "s");
}

function progress(parent, done, total, color = "done") {
  if (total) element("span", element("div", parent, null, "bar " + color)).style.width = Math.min(100, 100 * done / total) + "%";
}

function date(time) {
  if (!time) return "Not known";
  const when = new Date(time);
  const today = when.toDateString() === new Date(data.read_at).toDateString();
  const day = today ? "" : when.toLocaleDateString("en-GB", {day:"numeric", month:"short"}) + " ";
  return day + when.toTimeString().slice(0, 5);
}

function guardian(id) {
  return data.guardians.find(g => g.id === id)?.name || id || "Unassigned";
}

function groupName(group) {
  const repair = !group.path && guardianRepairs.ids?.includes(group.id);
  return repair ? group.name + " (" + guardianRepairs.mark + ")" : group.name;
}

function project(path) {
  return data.projects.find(p => p.path === path);
}

function heading(p) {
  return [p.goal, p.milestone].filter(Boolean).join(" › ");
}

function active(item) {
  return !!display[item.uid].active;
}

function recent(chat) {
  return display[chat.uid].color === "done";
}

function underWork(group, items) {
  return group?.path ? group.under_work : items.some(item => item.session ? recent(item) : active(item));
}

const toClose = item => !item.session && !active(item);
const projectById = id => data.projects.find(p => p.id === id);

function roadmapStatus(id) {
  return data.problems.some(p => p.about === "project" && p.id === id) ? "Roadmap not available" : "Loading…";
}

// An open chat has no window of its own, so it stands only on its Guardian's page.
const listed = item => !item.session || item.window;
const itemTitle = item => item.title || (item.session ? "Untitled conversation" : "Untitled run");

function inProject(item, p) {
  return p ? item.projects.includes(p.path) : !item.projects.length;
}

// The requests or letters that belong to one page.
const itemsOf = (items, group) => group ? items.filter(item => group.path ? item.project === group.id : item.guardian === group.id) : items;
const lettersFor = group => data.letters ? itemsOf(data.letters, group) : null;

function workFor(group) {
  if (!group) return work;
  return work.filter(item => group.path ? inProject(item, group) : item.guardian === group.id);
}

// The rows of a page. A Guardian's own page lists every conversation.
function shownFor(group) {
  return group && !group.path ? workFor(group) : workFor(group).filter(listed);
}

function waiting(group) {
  return itemsOf(data.needs, group).filter(need => !need.older).length;
}

const needsText = n => n + (n === 1 ? " needs you" : " need you");

function groupId(group) {
  return group ? (group.path ? "project:" : "guardian:") + group.id : "all";
}

const narrow = () => document.body.clientWidth <= 700;
const foldsKey = "legion-dashboard-folds";
const countNouns = {"needs-you":"request", inbox:"letter", goals:"goal", backlog:"backlog item", artifacts:"artifact", documents:"folder", history:"closed item"};
const spokenCount = (value, noun) => /^\d+$/.test(value) ? count(Number(value), noun || "item") : value === "?" ? "Count not known" : value;
let folds = {};
try { folds = JSON.parse(localStorage.getItem(foldsKey)) || {}; } catch {}

// On a phone a section folds under a line with its name and its number. Wider windows get the parent back.
function folding(parent, id, name, value, role, first = false) {
  if (!folded) return parent;
  const key = selection + "|" + id;
  const box = element("details", parent, null, id === "needs-you" ? "fold need" : "fold");
  box.open = folds[key] ?? (id === "needs-you" || first && !firstShown);
  if (id !== "now" || known) folds[key] ??= box.open;
  firstShown ||= first;
  const summary = element("summary", box);
  summary.dataset.id = "fold:" + id;
  const noun = id === "accounts" ? "account" : countNouns[id.split(":")[0]];
  pageName(summary, name, value == null ? [] : [[value, role, spokenCount(value, noun)]]);
  box.setOpen = open => {
    box.open = folds[key] = open;
    try { localStorage.setItem(foldsKey, JSON.stringify(folds)); } catch {}
  };
  summary.onclick = event => { event.preventDefault(); box.setOpen(!box.open); };
  return box;
}

// What a closed section of work says, and whether something runs in it.
function workValue(items) {
  const running = items.filter(item => !item.session && active(item)).length;
  if (running) return [running + " running", "running", true];
  return [known ? items.length || "quiet" : "?", "muted"];
}

function choose(id, openerId = null) {
  menuOpen = false;
  if (opened) closePanel(false);
  if (id !== selection) packQuery = "";
  selection = id;
  opened = openerId;
  setNotice("");
  main.scrollTop = 0;
  draw();
  navigate();
}

function pageName(parent, name, counts) {
  parent.setAttribute("aria-label", [name, ...counts.map(([, , hint]) => hint)].join(", "));
  element("span", parent, name, "nav-name").title = name;
  for (const [text, style, hint] of counts) element("small", parent, text, style).title = hint || "";
}

function navigation(list, group) {
  const id = groupId(group), items = workFor(group), amountWaiting = waiting(group);
  const n = items.filter(item => !item.session && active(item)).length;
  const name = group ? groupName(group) : "All work";
  const node = button(list, id, null, () => choose(id), "split");
  const counts = [];
  if (!known) counts.push(["?", "muted", "Work count not known"]);
  else if (n) counts.push([n, "running", count(n, "running item")]);
  if (amountWaiting) counts.push(["◆ " + amountWaiting, "owner", needsText(amountWaiting)]);
  pageName(node, name, counts);
  if (id === selection) node.setAttribute("aria-current", "page");
  if (known && !n && !amountWaiting && !underWork(group, items)) node.classList.add("quiet");
}

// Keep the reading address when the opener is a work item.
function opener(parent, id, text, render, style, address) {
  const node = button(parent, id, text, () => {
    const before = readPlace();
    setNotice("");
    opened = id;
    openedProject = address;
    panelPath.length = 0;
    showPanel(node, node);
    if (readPlace() !== before) navigate();
  }, style);
  node.render = render;
  return node;
}

function showPanel(node, source) {
  view.querySelector("[data-selected]")?.removeAttribute("data-selected");
  (find(returnTo) || source)?.closest(".row, .work, .it, .r, .q")?.setAttribute("data-selected", "");
  if (node.file && activeFile?.address === node.file.address) {
    if (activeFile.retry || activeFile.version !== node.file.version) {
      activeFile = {...activeFile, ...node.file};
      readFile(activeFile);
    }
    return;
  }
  releaseFileCopy(activeFile);
  activeFile = null;
  const scroll = panel.open ? panel.scrollTop : 0;
  details.replaceChildren();
  node.render();
  if (panel.open && !panel.contains(document.activeElement)) $("#close").focus({preventScroll:true});
  if (!panel.open) panel.showModal();
  panel.scrollTop = scroll;
}

function closePanel(refresh = true) {
  const before = readPlace();
  if (panel.open) panel.close();
  const focus = find(returnTo) || find(opened);
  releaseFileCopy(activeFile);
  opened = openedProject = returnTo = activeFile = null;
  panelPath.length = 0;
  view.querySelector("[data-selected]")?.removeAttribute("data-selected");
  details.replaceChildren();
  filterPacks();
  restoreFocus(focus);
  if (refresh && readPlace() !== before) navigate();
}

function backPanel() {
  if (!panelPath.length) return closePanel();
  const before = readPlace(), from = panelPath.pop();
  panel.scrollTop = 0;
  showWorkPanel(find(opened));
  find("detail:" + from.id)?.focus({preventScroll:true});
  if (readPlace() !== before) navigate();
}

$("#close").onclick = closePanel;
panel.oncancel = event => { event.preventDefault(); closePanel(); };
panel.onclose = () => { if (!panel.open && details.hasChildNodes()) closePanel(); };
if (!("closedBy" in panel)) {
  let startedOutside = false;
  const outside = event => {
    const {left, top, right, bottom} = panel.getBoundingClientRect();
    return event.clientX < left || event.clientX >= right || event.clientY < top || event.clientY >= bottom;
  };
  panel.onpointerdown = event => { startedOutside = event.button === 0 && outside(event); };
  panel.onclick = event => {
    if (startedOutside && outside(event)) closePanel();
    startedOutside = false;
  };
}

const panelEdge = $("#panel-edge");
const panelWidthKey = "legion-dashboard-panel-width";
try {
  const width = Number(localStorage.getItem(panelWidthKey));
  if (Number.isFinite(width) && width > 0) document.body.style.setProperty("--preferred-panel-width", width + "px");
} catch {}

let panelDrag;
panelEdge.onpointerdown = event => {
  if (event.button !== 0 || panelDrag) return;
  event.preventDefault();
  panelDrag = {id:event.pointerId, x:event.clientX, width:panel.getBoundingClientRect().width};
  panelEdge.setPointerCapture(event.pointerId);
  panel.classList.add("resizing");
};
panelEdge.onpointermove = event => {
  if (event.pointerId !== panelDrag?.id || (event.clientX === panelDrag.x && !panelDrag.moved)) return;
  panelDrag.moved = true;
  document.body.style.setProperty("--preferred-panel-width", (panelDrag.width + panelDrag.x - event.clientX) + "px");
};
panelEdge.onlostpointercapture = event => {
  if (event.pointerId !== panelDrag?.id) return;
  if (panelDrag.moved && panel.open) {
    const width = panel.getBoundingClientRect().width;
    document.body.style.setProperty("--preferred-panel-width", width + "px");
    try { localStorage.setItem(panelWidthKey, String(width)); } catch {}
  }
  panelDrag = null;
  panel.classList.remove("resizing");
};
panelEdge.ondblclick = () => {
  document.body.style.removeProperty("--preferred-panel-width");
  try { localStorage.removeItem(panelWidthKey); } catch {}
};

const navEdge = $("#nav-edge");
const navWidthKey = "legion-dashboard-nav-width";
const defaultNavWidth = 210;
let preferredNavWidth = defaultNavWidth, navWidth = defaultNavWidth, navDrag;
try {
  const width = Number(localStorage.getItem(navWidthKey));
  if (Number.isFinite(width) && width > 0) preferredNavWidth = width;
} catch {}

function sizeNavigation(width = preferredNavWidth) {
  preferredNavWidth = Math.min(480, Math.max(130, width));
  const viewport = document.body.clientWidth;
  navEdge.hidden = viewport <= 700;
  const maximum = Math.min(480, viewport - 306);
  if (navEdge.hidden) return;
  navWidth = Math.min(preferredNavWidth, maximum);
  document.body.style.setProperty("--nav-width", navWidth + "px");
  navEdge.setAttribute("aria-valuemax", maximum);
  navEdge.setAttribute("aria-valuenow", navWidth);
}

navEdge.onpointerdown = event => {
  if (event.button !== 0 || navDrag) return;
  event.preventDefault();
  navEdge.focus({preventScroll:true});
  navDrag = {id:event.pointerId, x:event.clientX, width:navWidth};
  navEdge.setPointerCapture(event.pointerId);
};
navEdge.onpointermove = event => {
  if (event.pointerId === navDrag?.id) sizeNavigation(navDrag.width + event.clientX - navDrag.x);
};
navEdge.onlostpointercapture = event => {
  if (event.pointerId !== navDrag?.id) return;
  navDrag = null;
  try { localStorage.setItem(navWidthKey, String(preferredNavWidth)); } catch {}
};
navEdge.ondblclick = () => {
  sizeNavigation(defaultNavWidth);
  try { localStorage.removeItem(navWidthKey); } catch {}
};
navEdge.onkeydown = event => {
  const widths = {ArrowLeft:navWidth - 10, ArrowRight:navWidth + 10, Home:130, End:480};
  if (!Object.hasOwn(widths, event.key)) return;
  event.preventDefault();
  sizeNavigation(widths[event.key]);
  try { localStorage.setItem(navWidthKey, String(preferredNavWidth)); } catch {}
};
window.addEventListener("resize", () => {
  sizeNavigation();
  if (data && narrow() !== folded) draw();
});
sizeNavigation();

function title(label, text) {
  element("h2", details, label);
  element("h3", details, text).id = "title";
}

function widget(parent, id, text, render, context) {
  const card = element("section", parent);
  const header = element("h2", card);
  const open = opener(header, id, text, render, undefined, context);
  card.onclick = event => { if (!event.target.closest("button") && getSelection()?.isCollapsed) open.click(); };
  return card;
}

const runSigns = {
  research: ["id", [["circle", {cx: 6.9, cy: 6.9, r: 4.6}], ["path", {d: "M10.4 10.4l3.6 3.6"}]]],
  plan: ["id", [["path", {d: "M6 4h7.5M6 8h7.5M6 12h5"}], ["path", {d: "M2.6 4h.3M2.6 8h.3M2.6 12h.3", "stroke-width": 2}]]],
  build: ["running", [["circle", {cx: 8, cy: 8, r: 6.2}], ["path", {d: "M6.6 5.4l4 2.6-4 2.6z", fill: "currentColor", stroke: "none"}]]],
  check: ["review", [["path", {d: "M1.5 8S4 3.8 8 3.8 14.5 8 14.5 8 12 12.2 8 12.2 1.5 8 1.5 8z"}], ["circle", {cx: 8, cy: 8, r: 1.9}]]],
};

function svgPart(tag, attributes) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  return node;
}

const runKindLabel = kind => kind ? kind[0].toUpperCase() + kind.slice(1) : "Work";

function runSign(kind) {
  const [color, parts] = runSigns[kind];
  const sign = svgPart("svg", {viewBox: "0 0 16 16", class: "run-kind-sign " + color, role: "img", "aria-label": runKindLabel(kind)});
  for (const [tag, attributes] of parts) sign.append(svgPart(tag, attributes));
  return sign;
}

function workCard(parent, item, hideGuardian = false) {
  const {label, color, kind, kindNote, kindColor, note, noteColor, age, runKind} = display[item.uid];
  const line = split(parent, itemTitle(item), label, color, true);
  if (runKind) line.firstChild.prepend(runSign(runKind));
  if (item.intent) element("span", parent, item.intent, "reason");
  if (note) element("div", parent, note, noteColor || "reason");
  const meta = element("span", parent, null, "meta");
  if (item.session && hideGuardian) meta.append(kind);
  if (kindNote) {
    element("span", meta, kindNote, kindColor);
    if (!hideGuardian) meta.append(" · ");
  }
  if (!hideGuardian) element("i", meta, guardian(item.guardian), "guardian");
  if (item.account) meta.append((meta.childNodes.length ? " · " : "") + item.account);
  if (age) meta.append(" · " + age);
}

function workRows(card, items, prefix, hideGuardian = false) {
  for (const item of items) {
    const row = opener(card, prefix + "/" + item.uid, null, () => workPanel(item), "work", item.task_key ? project(item.project)?.id : null);
    workCard(row, item, hideGuardian);
  }
  if (!items.length) element("div", card, known ? "No work" : "Not known", "muted");
}

function accountDot(parent, color) {
  if (!color) return;
  const dot = element("i", parent);
  dot.style.backgroundColor = color;
  dot.setAttribute("aria-hidden", "true");
}

function windowStory(parent, item, prefix, showProjects = false) {
  const {label, color, storyLine, accountColor, age} = display[item.uid];
  const box = element("div", parent, null, "window-story");
  const top = element("div", box, null, "top");
  const name = guardian(item.guardian);
  const title = itemTitle(item);
  const open = opener(top, prefix + item.uid, null, () => workPanel(item), "window-title");
  open.title = name + " · " + title;
  element("span", open, name, "guardian");
  open.append(" · " + title);
  if (item.account) {
    const account = element("span", top, "runs on ", "window-account");
    accountDot(account, accountColor);
    account.append(item.account);
  }
  const status = element("span", top, null, "window-status");
  if (item.working != null) element("span", status, label, "pill " + (color === "running" ? "wk" : "sb"));
  element("span", status, age);
  if (showProjects && item.projects.length) {
    const projects = element("div", box, null, "window-projects");
    for (const path of item.projects) {
      const p = project(path);
      if (p) button(projects, prefix + item.uid + ":" + p.id, p.name, () => choose(groupId(p)), "project");
    }
  }
  if (storyLine || item.story) {
    const p = element("p", box, storyLine);
    if (item.story) opener(p, prefix + item.uid + ":story", "Read the whole story", () => workPanel(item), "whole-story");
  }
}

function nowRows(parent, page, prefix, compact = page?.compact) {
  if (!page?.items?.length || !known) element("small", parent, known ? "No work" : "Not known");
  for (const id of page?.items || []) {
    const item = workById.get(id);
    if (!item) continue;
    if (item.session) {
      windowStory(parent, item, prefix);
      continue;
    }
    const {time, late, accountColor, color, runKind} = display[id];
    const row = opener(parent, prefix + id, null, () => workPanel(item), compact ? "r short" : "r", item.task_key ? project(item.project)?.id : null);
    row.setAttribute("aria-label", [runKindLabel(runKind), itemTitle(item), item.intent, guardian(item.guardian), item.account, time, late].filter(Boolean).join(" · "));
    if (runKind) row.append(runSign(runKind));
    const text = element("span", row, null, "tx");
    element("b", text, itemTitle(item)).title = itemTitle(item);
    if (!compact && item.intent) element("small", text, item.intent).title = item.intent;
    element("span", row, guardian(item.guardian), "gu");
    const account = element("span", row, null, "ac");
    accountDot(account, accountColor);
    account.append(item.account || "");
    const clock = element("span", row, time, "tm " + (late ? "late" : ["danger", "low"].includes(color) ? color : "muted"));
    if (!compact && late) element("small", clock, late);
  }
}

function nowSection(parent, page) {
  const running = page?.running ? page.running + " running" : "";
  const fold = folding(parent, "now", "Now", running || (known ? page?.items?.length || "quiet" : "?"), running ? "running" : "muted", !!running);
  const card = element("section", fold);
  const heading = element("h2", card, "Now");
  if (running) element("span", heading, running);
  return card;
}

function workList(label, items) {
  title(label, known || items.length ? count(items.length, "item") : "Not known");
  for (const item of items) workCard(element("div", details, null, "tile"), item);
}

function timeline(parent, label, value, stage, color = stage === "past" ? "done" : stage === "current" ? "running" : "muted") {
  const row = element("li", parent, null, stage);
  split(row, label, value, color);
  return row;
}

function workPanel(item) {
  title(item.session ? "Conversation" : runKindLabel(display[item.uid].runKind), itemTitle(item));
  if (item.intent) element("div", details, item.intent, "reason");
  if (item.session) {
    const {label, color, storyAge, reasons = []} = display[item.uid];
    element("div", details, label, color);
    if (item.story) {
      element("div", details, "Story · " + (storyAge || ""), "label");
      for (const line of item.story.split("\n")) element("div", details, line, "reason");
    }
    for (const reason of reasons) {
      element("div", details, reason.title, reason.color);
      for (const text of reason.items || []) element("div", details, text, "reason");
    }
  }
  if (!item.session) {
    const began = item.started || item.requested;
    const timed = active(item) || item.ended;
    if (timed) {
      const elapsed = display[item.uid].elapsed;
      const late = item.state === "overdue" || (item.expected_minutes && elapsed > item.expected_minutes);
      const role = late ? "low" : "running";
      const total = element("div", details, null, "total");
      element("b", total, elapsed + " min" + (late ? " !" : ""), "big " + role);
      element("span", total, item.expected_minutes ? "of " + item.expected_minutes + " expected" : "No estimate", "muted");
      progress(details, elapsed, item.expected_minutes, role);
    }
    const line = element("ol", details);
    timeline(line, "Given to " + item.account, date(item.requested), "past");
    timeline(line, item.ended ? "Started" : display[item.uid].state, item.started ? date(item.started) : "Not started", item.ended ? "past" : "current");
    if (item.ended) timeline(line, display[item.uid].state, date(item.ended), "past");
    if (timed && item.expected_minutes) timeline(line, "Expected end", date(Date.parse(began) + item.expected_minutes * 60000), "");
  }
  const facts = element("div", details, null, "facts");
  const who = element("div", facts);
  element("small", who, "Guardian", "muted");
  element("span", who, guardian(item.guardian), "guardian");
  const account = element("div", facts);
  element("small", account, "Account", "muted");
  account.append(item.account);
  if (item.session) {
    element("div", details, "Last activity · " + date(item.last_activity), "label");
    element("div", details, item.projects.map(path => project(path)?.name || path).join(", ") || "No project", "project");
  }
  const {taskLabel, taskMilestone} = display[item.uid];
  if (!taskLabel) return;
  element("div", details, taskLabel, "label");
  if (taskMilestone) {
    const roadmap = data.project.roadmap;
    const [goalId] = taskMilestone.slice("milestone:".length).split("/");
    const goal = roadmap.goals.find(item => item.id === goalId);
    const milestone = (goal ? goal.milestones : roadmap.milestones)?.find(item => milestoneKey(item) === taskMilestone);
    description(details, milestone?.description);
    for (const task of milestone?.tasks || []) taskRow(details, task, item.task_key.split("/")[1]);
  }
  const others = work.filter(other => other !== item && other.project === item.project && other.task_key === item.task_key);
  if (others.length) element("div", details, "Other runs for this task", "label");
  for (const other of others) workCard(element("div", details, null, "tile"), other);
}

function needWhere(need, showProject, showGuardian, closed = true) {
  return [showProject && projectById(need.project)?.name, showGuardian && guardian(need.guardian), closed && need.chat_closed && "chat closed"].filter(Boolean).join(" · ");
}

function needTile(parent, need) {
  element("div", parent, need.text, "need-text");
  element("div", parent, needWhere(need, true, true), "meta");
  element("div", parent, "Last confirmed " + date(need.confirmed), "meta");
  if (need.details) element("div", parent, need.details, "need-details");
  if (need.link) {
    const link = element("a", element("div", parent), need.link);
    link.href = need.link;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
  }
}

function letterCount(n) {
  return count(n, "letter") + (n === 1 ? " needs you" : " need you");
}

function inboxPanel(name, letters) {
  title("Inbox" + (name ? " · " + name : ""), letters ? letterCount(letters.length) : "Not known");
  for (const letter of letters || []) {
    const card = element("div", details, null, "tile");
    const to = letter.guardian ? guardian(letter.guardian) : projectById(letter.project)?.name || "Unassigned";
    element("b", card, (letter.sender || "Unknown sender") + " → " + to, "guardian");
    element("div", card, "Written " + date(letter.saved_at * 1000), "meta");
    element("div", card, letter.reason, "owner");
  }
  element("div", details, "Read, give or delete a letter", "label");
  element("div", details, "In legion, page Inbox", "reason");
}

function inboxWidget(parent, group = null) {
  const letters = lettersFor(group);
  const render = () => inboxPanel(group?.name, letters);
  const card = widget(folding(parent, "inbox", "Inbox", letters ? letters.length : "?", "owner"), "inbox", "Inbox", render);
  if (letters?.length) element("span", card.querySelector("h2"), letters.length, "owner");
  for (const letter of letters || []) {
    const where = projectById(letter.project);
    const label = group?.path && letter.guardian ? "Letter to " + guardian(letter.guardian) : where ? "Letter in " + where.name : "Letter";
    split(opener(card, "letter:" + letter.id, null, render, "row"), label, "needs you", "owner");
  }
  if (!letters?.length) element("div", card, letters ? "No letters need you" : "Not known", "muted");
}

function needsPanel(heading, needs) {
  title("Needs you", heading);
  for (const need of needs) needTile(element("div", details, null, "tile"), need);
}

function needsWidget(parent, group) {
  const all = itemsOf(data.needs, group), needs = all.filter(need => !need.older), older = all.filter(need => need.older);
  const amount = needs.length;
  const quiet = !amount && !lettersFor(group)?.length;
  if (!amount && !older.length && !quiet) return;
  const card = amount ? widget(folding(parent, "needs-you", "Needs you", amount, "owner"), "needs-you", "Needs you", () => needsPanel(needsText(amount), needs)) : element("section", parent);
  card.className = amount ? "needs attention" : "needs";
  if (amount) element("span", card.querySelector("h2"), amount, "owner");
  for (const need of needs) {
    const row = opener(card, "need:" + need.id, null, () => needsPanel(need.text, [need]), "row");
    const age = display["need:" + need.id].age;
    split(row, need.text, age, "muted");
    element("span", row, needWhere(need, true, false), "meta");
  }
  if (quiet) element("div", card, "Nothing needs you", "quiet");
  if (older.length) {
    const text = count(older.length, "older line");
    opener(card, "older", text, () => needsPanel(text, older), "row muted");
  }
}

function overviewNeedsWidget(parent, group) {
  const lines = itemsOf(data.needs, group);
  const needs = lines.filter(need => !need.older);
  const older = lines.filter(need => need.older);
  if (!needs.length && !lettersFor(group)?.length) element("p", parent, "Nothing needs you", "calm");
  if (needs.length) {
    const fold = folding(parent, "needs-you", "Needs you", needs.length, "owner");
    const card = element("section", fold, null, "ask");
    const heading = element("h2", card);
    opener(heading, "needs-you", "Needs you", () => needsPanel(needsText(needs.length), needs));
    element("span", heading, needs.length);
    for (const need of needs) {
      const row = opener(card, "need:" + need.id, null, () => needsPanel(need.text, [need]), "q");
      const text = element("span", row);
      element("b", text, need.text);
      const summary = overviewNeeds?.[need.id]?.[group ? "summary" : "all"];
      if (summary) element("small", text, summary);
      element("span", row, guardian(need.guardian), "gu");
      element("span", row, "›", "ch").setAttribute("aria-hidden", "true");
    }
  }
  if (older.length) {
    const text = count(older.length, "older line");
    opener(parent, "older", text, () => needsPanel(text, older), "row muted");
  }
}

function description(parent, text) {
  if (text) element("div", parent, text, "description muted");
}

const itemPacks = id => projectView?.packs_by_item?.[id] || [];
const taskPacks = task => itemPacks(task.milestoneId + "/" + task.id);

function packCount(parent, packs) {
  if (packs?.length) element("div", parent, count(packs.length, "artifact"), "muted");
}

function packLinks(packs = []) {
  if (packs.length) element("div", details, "Artifacts", "muted");
  for (const {title, address} of packs) {
    button(details, "work-pack:" + address, title, () => choose("project:" + address.slice(0, address.lastIndexOf("/")), "pack:" + address), "work-detail");
  }
}

function taskKey(task) {
  return "task:" + task.goalId + "/" + task.milestoneId + "/" + task.id;
}

function childOpener(parent, id, text, place = data.project.id + "/goals/" + id, style = "work-detail") {
  return button(parent, "detail:" + id, text, () => {
    const before = readPlace();
    setNotice("");
    panelPath.push({id, place});
    panel.scrollTop = 0;
    showWorkPanel(find(opened));
    if (readPlace() !== before) navigate();
  }, style);
}

function taskRow(parent, task, selected) {
  const row = element("div", parent, null, "row");
  const node = childOpener(row, taskKey(task), null);
  split(node, task.id + " " + task.title, task.status, roles[task.status]);
  if (selected === task.id) row.setAttribute("data-selected", "");
  taskNotes(row, task);
  packCount(row, taskPacks(task));
}

function taskNotes(parent, task) {
  description(parent, task.description);
  description(parent, task.pauseNote);
  if (task.status === "waiting") element("div", parent, task.waitingOn, "muted");
}

function milestoneKey(item) {
  return "milestone:" + item.goalId + "/" + item.id;
}

function workDetail(id, file) {
  if (id?.startsWith("file:")) return file && (() => filePanel(file));
  if (!id || !projectView) return;
  const [kind, key] = id.split(":");
  if (!key || !["goal", "milestone", "task"].includes(kind)) return;
  const [goalId, milestoneId] = key.split("/");
  const entry = projectView.goals?.[goalId], roadmap = data.project.roadmap;
  const goal = entry && roadmap.goals.find(item => item.id === goalId);
  if (kind === "goal") return goal && (() => goalPanel(goal, entry));
  const milestone = (goal ? goal.milestones : roadmap.milestones)?.find(item =>
    item.goalId === goalId && item.id === milestoneId && item.status !== "dropped");
  if (kind === "milestone") return milestone && (() => milestonePanel(goal, milestone));
  const task = (milestone?.tasks || roadmap.tasks).find(item => taskKey(item) === id);
  if (task) return () => taskPanel(task);
}

function showWorkPanel(root) {
  let id = panelPath.at(-1)?.id;
  const documents = opened?.startsWith("documents:");
  if (!root && documents && panel.open
      && artifacts?.documents?.failed) return true;
  const folder = root?.fileGroup;
  const file = folder?.files?.find(file => "file:" + file.address === id);
  if (folder && id && !file) {
    panelPath.pop();
    id = null;
    panel.scrollTop = 0;
    setNotice("The item is no longer shown.");
  }
  id ||= openedProject?.match(/^[^/]+\/goals\/(.+)$/)?.[1];
  const render = id ? workDetail(id, file) : root?.render;
  if (render) {
    showPanel({render, file}, root);
    return true;
  }
  const history = opened?.startsWith("history:"), openedPack = opened?.startsWith("pack:");
  closePanel(!history);
  setNotice(history || openedPack || documents ? "The item is no longer shown." : "That item is no longer available.");
  return false;
}

function ownerWords(id) {
  const words = projectView?.opened_words;
  if (words?.id !== id || readPlace() !== data.project.id + "/goals/" + id) return;
  if (words.error) element("div", details, words.error, "muted");
  else {
    element("div", details, "Your words", "label");
    formattedText(details, words.text);
  }
}

function closingRows(parent, milestone) {
  for (const row of projectView?.closing?.[milestoneKey(milestone)] || []) {
    const block = element("div", parent, null, "row");
    split(block, row.label.text, row.value.text, row.value.role);
    for (const note of row.notes || []) description(block, note.text);
  }
}

function taskPanel(task) {
  title("Task", task.title);
  split(details, task.id, task.status, roles[task.status]);
  taskNotes(details, task);
  if (task.result) element("div", details, task.result, "reason");
  ownerWords(taskKey(task));
  packLinks(taskPacks(task));
}

function goalPanel(goal, {steps = [], notes = [], badge}) {
  title(badge?.text ? "Goal · " + badge.text : "Goal", goal.title);
  element("div", details, goal.status, roles[goal.status]);
  description(details, goal.description);
  description(details, goal.pauseNote);
  for (const cell of notes) {
    if (cell.progress != null) progress(details, cell.progress, 1, cell.role);
    else element("div", details, cell.text, cell.role === "muted" ? "meta" : cell.role);
  }
  ownerWords("goal:" + goal.id);
  const line = steps.length ? element("ol", details) : null;
  for (const {id, label, value, notes = [], stage = ""} of steps) {
    const milestone = goal.milestones?.find(item => milestoneKey(item) === id);
    const row = milestone ? element("li", line, null, stage) : timeline(line, label.text, value.text, stage, value.role);
    if (milestone) split(milestone.status === "dropped" ? row : childOpener(row, id, null), label.text, value.text, value.role);
    for (const note of notes) element("div", row, note.text, note.role);
    if (milestone?.status === "dropped") continue;
    for (const task of milestone?.tasks || []) taskRow(row, task);
    if (milestone) closingRows(row, milestone);
  }
  packLinks(itemPacks(goal.id));
}

function milestonePanel(goal, milestone) {
  title("Milestone", milestone.title);
  element("div", details, projectView.milestone_states[milestoneKey(milestone)], roles[milestone.status]);
  description(details, milestone.description);
  description(details, milestone.pauseNote);
  const tasks = (milestone.tasks || []).filter(task => task.status !== "dropped");
  const done = tasks.filter(task => task.status === "done").length;
  split(element("div", details, null, "label"), goal ? "Goal · " + goal.title : "Without a goal", tasks.length ? done + " of " + tasks.length : "", roles[milestone.status]);
  progress(details, done, tasks.length);
  if (milestone.status === "waiting") element("div", details, milestone.waitingOn, "muted");
  ownerWords(milestoneKey(milestone));
  packLinks(itemPacks(milestone.id));
  for (const task of milestone.tasks || []) taskRow(details, task);
  closingRows(details, milestone);
}

function projectCard(parent, box, rowPanel = row => workDetail(row.id), first = false) {
  const headingPanel = workDetail(box.id);
  const place = folding(parent, box.id, box.title.text, box.badge?.text || box.rows.length, "muted", first);
  const card = headingPanel ? widget(place, box.id, box.title.text, headingPanel, box.context) : element("section", place);
  card.className = box.timeline ? "goal-summary" : "project-box";
  const heading = card.querySelector("h2") || element("h2", card, box.title.text);
  if (box.badge?.text) element("span", heading, box.badge.text, box.badge.role || "muted");
  for (const cell of box.intro || []) {
    if (cell.progress != null) progress(card, cell.progress, 1, cell.role);
    else if (cell.role === "strong") element("h3", card, cell.text);
    else description(card, cell.text);
  }
  if (box.timeline) {
    const line = element("ol", card, null, "milestone-line");
    for (const step of box.rows) {
      const slot = element("li", line, null, step.stage);
      const render = rowPanel?.(step);
      const node = render ? opener(slot, box.id + ":" + step.id, null, render, undefined, step.context) : slot;
      if (!render) slot.onclick = event => event.stopPropagation();
      const label = step.label.text ?? "";
      element("b", node, label).title = label;
      element("span", node, step.value.text, "state " + step.value.role);
      if (step.id) packCount(node, itemPacks(step.id.split("/").at(-1)));
    }
  }
  for (const row of [...(box.timeline ? [] : box.rows), ...(box.footer ? [box.footer] : [])]) {
    const id = box.id === "also-in-work" ? row.id : box.id + ":" + (row.id || "");
    const style = "row " + (row.label.role || "");
    const render = rowPanel?.(row);
    const node = row.target ? button(card, id, null, () => choose(row.target), style)
      : render ? opener(card, id, null, render, style, row.context)
      : headingPanel && row.id ? button(card, id, null, () => { returnTo = id; heading.querySelector("button").click(); }, style)
      : element("div", card, null, style);
    split(node, row.label.text, row.value?.text, row.value?.role);
    for (const note of row.notes || []) element("div", node, note.text.trimStart(), "description " + (note.role || "muted"));
  }
}

const pageNames = {goals:"Goals", backlog:"Backlog", artifacts:"Artifacts", history:"History"};
const tagsText = pack => (pack.tags || []).map(tag => "#" + tag).join(" ");
const searchForm = text => text.toLowerCase().normalize("NFC");

function filterPacks() {
  if (!packEmpty) return;
  const words = searchForm(packQuery).split(/[\p{White_Space}\x1c-\x1f]+/u).filter(Boolean);
  for (const [pack, row] of packRows) {
    const text = searchForm(pack.title + " " + (pack.description || ""));
    row.hidden = opened !== "pack:" + pack.address && !words.every(word =>
      word.startsWith("#") ? (pack.tags || []).some(tag => searchForm(tag).startsWith(word.slice(1))) : text.includes(word));
  }
  const noResults = words.length > 0 && !packRows.some(([, row]) => !row.hidden);
  if (packCard) packCard.hidden = noResults;
  packEmpty.hidden = !noResults && artifacts?.count !== "0";
  packEmpty.textContent = noResults ? "Nothing found." : packEmpty.hidden ? "" : "No artifacts yet.";
}

function artifactsView() {
  packSearch = element("input", view, null, "pack-search");
  packSearch.dataset.id = "pack-search";
  packSearch.setAttribute("aria-label", "Search");
  packSearch.placeholder = "Search";
  packSearch.value = packQuery;
  packSearch.oninput = () => {
    if (folded) packCard?.parentElement.setOpen(true);
    packQuery = packSearch.value;
    filterPacks();
  };
  packSearch.oncompositionstart = () => { composingSearch = true; };
  packSearch.oncompositionend = () => {
    composingSearch = false;
    packSearch.oninput();
    if (drawPending) draw();
  };
  for (const problem of artifacts?.problems || []) element("div", view, problem.message, "low");
  packEmpty = element("p", view, null, "muted");
  if (artifacts?.packs?.length) {
    packCard = element("section", folding(view, "artifacts", "All", artifacts.count, "muted", true), null, "project-box");
    element("h2", packCard, "All");
  }
  for (const pack of artifacts?.packs || []) {
    const row = element("div", packCard, null, "row pack-row");
    const star = button(row, "pin:" + pack.address, pack.pinned ? "★" : "☆", event => {
      if (event.detail < 2) return pinPack(pack, event.detail === 0);
    }, "pack-pin");
    star.setAttribute("aria-label", "Pin " + pack.title);
    star.setAttribute("aria-pressed", String(pack.pinned));
    const node = opener(row, "pack:" + pack.address, null, () => packPanel(pack), "pack-open");
    node.fileGroup = pack;
    split(node, pack.title, pack.date, "muted");
    description(node, pack.description);
    if (pack.tags?.length) {
      const tags = element("div", row, null, "pack-tags");
      for (const tag of pack.tags) button(tags, "tag:" + pack.address + ":" + tag, "#" + tag, () => {
        packSearch.value = "#" + tag;
        packSearch.focus();
        packSearch.oninput();
      }, "pack-tag");
    }
    packRows.push([pack, row, node]);
  }
  filterPacks();
  projectDocumentsView();
}

function projectDocumentsView() {
  const documents = artifacts?.documents;
  if (!documents) return;
  const card = element("section", folding(view, "documents", "Project documents", (documents.folders || []).length, "muted"), null, "project-box");
  element("h2", card, "Project documents");
  if (documents.message) element("p", card, documents.message, "muted");
  for (const folder of documents.folders || []) {
    const node = opener(card, "documents:" + folder.address, null, () => {
      title("Project documents", folder.title);
      fileRows(folder.files);
    }, "row");
    node.fileGroup = folder;
    split(node, folder.title, String(folder.files.length), "muted");
  }
}

async function pinPack(pack, keyboard) {
  const query = new URLSearchParams({place:pack.address, pinned:String(!pack.pinned)});
  try {
    const reply = await request("/dashboard/pin?" + query, key, {method:"POST", referrerPolicy:"same-origin"});
    if (reply.status !== 204) throw new Error();
    setNotice("");
    pinFocus = keyboard ? "pin:" + pack.address : null;
    navigate();
  } catch {
    setNotice("The pin could not be saved. Try again.");
  }
}

function packPanel(pack) {
  title("Artifacts", pack.title);
  element("div", details, pack.date, "muted");
  description(details, pack.description);
  description(details, tagsText(pack));
  if (pack.workTitle) element("div", details, "Belongs to · " + pack.workTitle, "muted");
  fileRows(pack.files);
}

function fileRows(files) {
  for (const file of files || []) {
    split(childOpener(details, "file:" + file.address, null, "", "row work-detail"), file.name, file.sizeText, "muted");
  }
}

function filePanel(file) {
  title("Artifacts", file.name);
  const sizeNode = element("div", details, file.sizeText, "muted");
  const body = element("div", details, "Loading…");
  activeFile = {...file, sizeNode, body};
  readFile(activeFile);
}

async function readFile(file) {
  file.retry = false;
  try {
    const reply = await request("/dashboard/file?" + new URLSearchParams({place:file.address}), key);
    if (activeFile !== file) return;
    if (reply.status === 404) {
      backPanel();
      setNotice("The item is no longer shown.");
      return;
    }
    if (!reply.ok) throw new Error();
    const tag = {picture:"img", sound:"audio", video:"video"}[file.kind];
    if (tag && /^(image|audio|video)\//.test(reply.headers?.get("Content-Type") || "")) {
      const copy = await reply.blob();
      if (activeFile !== file) return;
      const media = document.createElement(tag);
      if (tag === "img") media.alt = file.name;
      else {
        media.controls = true;
        media.preload = "none";
      }
      media.onerror = () => {
        file.shown = false;
        if (activeFile === file) replaceFile(file, {problem:tag === "img" ? "This file could not be read. Try again." : "Your browser cannot play this file."});
      };
      replaceFile(file, {}, media);
      file.objectUrl = URL.createObjectURL(copy);
      media.src = file.objectUrl;
      file.shown = true;
      return;
    }
    const answer = await reply.json();
    if (activeFile !== file) return;
    if (file.kind === "page" && /^dt-[0-9a-f]{64}$/.test(answer.box)) {
      const frame = document.createElement("iframe");
      frame.title = file.name;
      frame.setAttribute("sandbox", "");
      frame.src = "/dashboard/box?" + new URLSearchParams({page:answer.box});
      replaceFile(file, {}, frame);
      file.shown = true;
    } else {
      replaceFile(file, answer);
      file.shown = Array.isArray(answer.parts);
    }
  } catch {
    if (activeFile !== file) return;
    if (file.shown) file.retry = true;
    else replaceFile(file, {problem:"This file could not be read. Try again."});
  }
}

function releaseFileCopy(file) {
  if (!file?.objectUrl) return;
  URL.revokeObjectURL(file.objectUrl);
  delete file.objectUrl;
}

function replaceFile(file, answer, node) {
  const scroll = panel.scrollTop;
  releaseFileCopy(file);
  file.sizeNode.textContent = file.sizeText;
  file.body.textContent = answer.problem || "";
  if (node) file.body.append(node);
  else formattedText(file.body, answer);
  panel.scrollTop = scroll;
}

function historyPanel(row) {
  const openedFile = historyPage?.opened;
  const loaded = openedFile && openedFile.address === openedProject;
  title(row.kind[0].toUpperCase() + row.kind.slice(1), row.title);
  element("div", details, row.outcome + " · " + row.when, "muted");
  packLinks(row.packs);
  if (row.why && (row.legacy || !loaded)) element("div", details, row.why, "reason");
  if (!loaded) {
    if (row.address) element("div", details, "Loading…", "muted");
    return;
  }
  for (const line of openedFile.lines || []) {
    if (line.parts) formattedText(details, line);
    else element("div", details, line.text, "history-text " + (line.role || ""));
  }
}

function historyView() {
  if (data.project.history_count == null) {
    element("p", view, "Loading…", "muted");
    return;
  }
  const days = historyPage?.days || [];
  if (!days.length) element("p", view, historyPage?.has_problems ? "Not known" : "No closed items.", "muted");
  for (const day of days) {
    const card = element("section", folding(view, "history:" + day.id, day.label, day.rows.length, "muted", true), null, "day");
    if (!folded) element("h2", card, day.label);
    for (const row of day.rows) {
      const style = ["dropped", "removed"].includes(row.outcome) ? "it off" : "it";
      const node = row.address && row.address === historyPage?.unavailable
        ? element("div", card, null, style)
        : opener(card, "history:" + row.id, null, () => historyPanel(row), style, row.address);
      node.append($("#kind-" + row.kind).content.cloneNode(true));
      const text = element("span", node);
      element("b", text, row.title);
      const second = [row.inside, row.packs?.length && count(row.packs.length, "artifact")].filter(Boolean).join(" · ");
      if (second) element("small", text, second);
      if (row.outcome !== "done") element("span", element("span", node, null, "stt"), row.outcome);
    }
  }
}

function pageView(group, page) {
  element("b", element("header", view), group.name + " › " + pageNames[page], "project");
  if (page === "artifacts") {
    if (artifacts?.owner === groupId(group).replace(/^project:/, "")) artifactsView();
    return;
  }
  if (data.project?.id !== group.id || !projectView) return;
  const {goals_box, on_its_own, backlog} = projectView;
  if (page === "history") {
    historyView();
    return;
  }
  if (page === "backlog") {
    projectCard(view, backlog, row => {
      const item = data.project.backlog_items.find(item => "backlog:" + item.id === row.id);
      if (!item) return;
      return () => {
        title("Backlog · " + row.value.text, item.title);
        packLinks(itemPacks(item.id));
        formattedText(details, projectView.backlog_reasons?.[item.id]);
      };
    }, true);
    return;
  }
  const {left, right} = columns();
  projectCard(left, goals_box, undefined, true);
  projectCard(right, on_its_own, undefined, true);
}

function accountWidget(parent, items) {
  const amount = new Set(items.map(item => item.account)).size;
  const card = widget(folding(parent, "accounts", "Accounts at work", amount, "muted"), "accounts", "Accounts at work", () => workList("Accounts at work", items));
  for (const account of new Set(items.map(item => item.account))) {
    const row = opener(card, "account:" + account, null, () => accountWorkPanel(account, work.filter(item => item.account === account)), "row");
    split(row, account, count(items.filter(item => item.account === account).length, "item"), "running");
  }
  if (!items.length) element("div", card, known ? "No work" : "Not known", "muted");
}

function accountWorkPanel(account, items) {
  title("Account", account);
  for (const p of [...data.projects, null]) {
    const group = items.filter(item => inProject(item, p));
    if (!group.length) continue;
    element("div", details, p?.name || "No project", "label project");
    for (const item of group) workCard(element("div", details, null, "tile"), item);
  }
}

function roadmapOverview(parent, box, goal = false) {
  const fold = folding(parent, goal ? box.id : "milestone", box.title.text, box.badge?.text, "muted");
  const card = element("section", fold, null, goal ? "goal" : "current-milestone");
  const render = workDetail(box.id);
  const heading = element("h2", card, render ? null : box.title.text);
  if (render) opener(heading, box.id, box.title.text, render, undefined, box.context);
  for (const intro of box.intro || []) element(intro.role === "strong" ? "h3" : "small", card, intro.text);
  if (box.badge?.text) element(goal ? "span" : "small", goal ? heading : card, box.badge.text);
  const line = box.timeline ? element("div", card, null, "line") : element("ul", card);
  if (box.timeline) line.style.gridTemplateColumns = "repeat(" + box.rows.length + ",minmax(0,1fr))";
  for (const row of box.rows) {
    const detail = workDetail(row.id);
    const style = box.timeline ? "m " + (row.stage === "current" ? "now" : row.stage || "future") : row.mark?.text ? "task " + row.mark.fallback : "milestone-note";
    const slot = element(box.timeline ? "div" : "li", line, null, style);
    const summary = style === "milestone-note" && row.value?.text ? row.label.text + " · " + row.value.text : row.label.text;
    const label = detail ? opener(slot, box.id + ":" + row.id, row.label.text, detail, undefined, row.context)
      : row.id === "more" && render ? opener(slot, box.id + ":more", row.label.text, render, undefined, box.context)
      : element("span", slot, summary);
    if (row.mark?.fallback || (box.timeline && row.value?.text)) label.setAttribute("aria-label", row.label.text + " · " + (row.mark?.fallback || row.value.text));
    if (!box.timeline) {
      for (const note of row.notes || []) element("small", slot, note.text.trimStart(), "description " + (note.role || "muted"));
    }
  }
  if (box.footer) {
    const footer = element("div", card, null, "foot");
    button(footer, box.id + ":" + box.footer.id, box.footer.label.text, () => choose(box.footer.target));
  }
}

function columns() {
  const grid = element("div", view, null, "grid");
  return {left:element("div", grid), right:element("div", grid)};
}

function focusView(group) {
  const items = shownFor(group);
  const head = element("header", view);
  const name = element("div", head);
  element("b", name, group.name, group.path ? "project" : "guardian");
  const amountWaiting = waiting(group);
  if (amountWaiting && !group.path) element("span", name, needsText(amountWaiting), "pill owner");
  if (group.path) {
    const projectDetails = data.project?.id === group.id && projectView;
    view.className = "overview";
    overviewNeedsWidget(view, group);
    workProblems();
    const grid = element("div", view, null, "cols");
    const left = element("div", grid), right = element("div", grid);
    const now = overview?.project?.find(entry => entry.id === groupId(group))?.now;
    nowRows(nowSection(left, now), now, "now/");
    if (!data.letters || lettersFor(group).length) inboxWidget(left, group);
    if (projectDetails) {
      roadmapOverview(right, projectDetails.milestone);
      for (const box of projectDetails.top) roadmapOverview(view, box, true);
    } else {
      const status = roadmapStatus(group.id);
      for (const [parent, id, name] of [[right, "milestone", "Current milestone"], [view, "goal", "Goal"]]) {
        const card = element("section", folding(parent, id, name, status, "muted"));
        element("h2", card, name);
        element("small", card, status);
      }
    }
  } else {
    workProblems();
    if (guardianRepairs.ids?.includes(group.id)) element("div", head, guardianRepairs.detail, "muted");
    const {left, right} = columns();
    view.className = "overview guardian-overview";
    const windows = items.filter(item => item.session && item.window);
    const remaining = items.filter(item => !item.session || !item.window);
    const projects = [...data.projects, null].filter(p => remaining.some(item => inProject(item, p)));
    const closing = items.filter(toClose).length;
    element("div", head, known || items.length ? (items.length - closing) + " running or open · " + closing + " to close · " + count(projects.filter(Boolean).length, "project") : "Not known", "muted");
    needsWidget(left, group);
    for (const item of windows) windowStory(left, item, "window/", true);
    for (const p of projects) {
      const rows = remaining.filter(item => inProject(item, p));
      const id = "group:" + (p?.id || "");
      const card = widget(folding(left, id, p?.name || "No project", ...workValue(rows)), id, null, () => workList(open.textContent, rows));
      const open = card.querySelector("button");
      element("span", open, p?.name || "No project", p ? "project" : "");
      if (p && heading(p)) open.append(" · " + heading(p));
      workRows(card, rows, id, true);
    }
    inboxWidget(right, group);
    accountWidget(right, items);
  }
}

function quotaStatus() {
  const minutes = Math.max(0, Math.floor((Date.now() - Date.parse(quota?.read_at)) / 60000));
  const age = quota?.read_at && (minutes ? "read " + minutes + " min ago" : "read just now");
  return [age, quotaFailed && "Limits read failed."].filter(Boolean).join(" · ") || "Loading…";
}

function quotaCountdown(resetAt, now) {
  const seconds = Math.max(0, (resetAt - now) / 1000);
  const unit = resetUnits.find(unit => seconds >= unit.seconds) ?? resetUnits.at(-1);
  const count = Math.ceil(seconds / unit.seconds);
  return resetCountdown.replace("{count}", count).replace("{unit}", count === 1 ? unit.one : unit.many);
}

function showQuotaCountdown(parent, at) {
  const resetAt = Date.parse(at);
  const countdown = element("span", parent, quotaCountdown(resetAt, Date.now()), "quota-countdown");
  countdown.dataset.resetAt = resetAt;
}

function quotaBlock(parent, subscription, expanded) {
  const name = element("div", parent, null, "an");
  accountDot(name, subscription.color);
  name.append(subscription.name);
  if (subscription.blocked && (expanded || !subscription.windows.some(window => window.reset_at === subscription.blocked.reset_at))) {
    const blocked = subscription.blocked;
    const when = element("small", parent, null, "quota-when");
    element("span", when, blocked.out, blocked.role);
    when.append(blocked.until + " ");
    showQuotaCountdown(when, blocked.reset_at);
  }
  if (expanded) {
    for (const mate of subscription.mates) element("small", parent, "↳ " + mate);
  }
  if (subscription.status) element("small", parent, subscription.status);
  if (expanded && subscription.reason) element("small", parent, subscription.reason);
  for (const fact of [...subscription.windows, subscription.paid].filter(Boolean)) {
    const style = fact.role === "low" ? " low" : fact.role === "empty" ? " out" : "";
    const line = element("div", parent, null, "lb" + style);
    element("span", line, fact.label);
    if (fact.percent !== null) {
      const bar = element("u", line);
      element("i", bar).style.width = Math.max(0, Math.min(100, fact.percent)) + "%";
      bar.setAttribute("aria-hidden", "true");
    }
    element(fact.percent === null ? "span" : "b", line, fact.text + (style ? " !" : ""), "quota-value");
    if (fact.reset_at) {
      const when = element("small", line);
      showQuotaCountdown(when, fact.reset_at);
      when.append(" · " + fact.reset);
    } else if (fact.reset_note) {
      element("small", line, fact.reset_note);
    }
  }
}

// The window with the least left, which a closed Limits section names.
function lowestLimit(subscriptions = []) {
  const windows = subscriptions.flatMap(subscription => subscription.windows.map(window => ({...window, name:subscription.name})));
  const lowest = windows.filter(window => window.percent !== null).sort((a, b) => a.percent - b.percent)[0];
  if (!lowest) return [quotaStatus(), "muted"];
  const warning = lowest.role === "low" || lowest.role === "empty";
  return [lowest.name + " " + lowest.text + (warning ? " !" : ""), lowest.role];
}

function drawLimits(place) {
  const focused = place.contains(document.activeElement) && document.activeElement.dataset.id;
  const subscriptions = quota?.subscriptions;
  place.replaceChildren();
  place.hidden = subscriptions?.length === 0 && !quotaFailed;
  if (place.hidden) {
    if (opened === "limits") closePanel();
    if (focused) restoreFocus();
    return;
  }
  const fold = folding(place, "limits", "Limits", ...lowestLimit(subscriptions ?? []));
  const card = element("section", fold, null, "limits");
  const heading = element("h2", card);
  const render = () => {
    title("Limits", "What is left on each account");
    const limits = element("div", details, null, "limits");
    element("small", limits, quotaStatus(), "quota-status");
    for (const subscription of subscriptions || []) quotaBlock(element("div", limits, null, "ab"), subscription, true);
  };
  opener(heading, "limits", "Limits", render);
  element("span", fold === place ? heading : card, quotaStatus(), "quiet quota-status");
  const boxes = element("div", card, null, "lims");
  for (const subscription of subscriptions || []) quotaBlock(element("div", boxes, null, quota.compact ? "ab sm" : "ab"), subscription, false);
  if (focused) restoreFocus(find(focused));
}

function accountsAtWork(parent, groups) {
  element("h2", parent, "Accounts at work");
  for (const group of groups || []) {
    const card = element("div", parent, null, "at");
    const person = data.guardians.find(g => g.id === group.guardian);
    element("b", card, person ? groupName(person) : group.guardian);
    if (group.own?.length) {
      const own = element("small", card, "runs on ");
      for (const [index, account] of group.own.entries()) {
        if (index) own.append(" · ");
        accountDot(own, account.color);
        own.append(account.name);
      }
    }
    for (const account of group.workers || []) {
      const row = opener(card, "account:" + group.guardian + ":" + account.tool + ":" + account.name, null, () => {
        const runs = work.filter(item => !item.session && active(item) && item.guardian === group.guardian && item.tool === account.tool && item.account === account.name);
        accountWorkPanel(account.name, runs);
      }, "at-row");
      const name = element("span", row);
      accountDot(name, account.color);
      name.append(account.name);
      element("span", row, account.count);
    }
  }
  if (!known || !groups?.length) element("small", parent, known ? "No work" : "Not known");
}

function allWork() {
  view.className = "overview aw";
  element("h1", view, "All work");
  overviewNeedsWidget(view, null);
  workProblems();
  if (!data.letters || data.letters.length) inboxWidget(view);
  const limits = element("div", view, null, "limits-place");
  const grid = element("div", view, null, "cols");
  const left = element("div", grid), right = element("div", grid);
  const now = nowSection(left, overview?.now);
  for (const group of overview?.[by] || []) {
    const card = element("div", now, null, "pr");
    const heading = element("h3", card);
    if (group.id) button(heading, "card:" + group.id, group.name, () => choose(group.id));
    else heading.textContent = group.name;
    if (group.roadmap) element("small", card, group.roadmap);
    nowRows(card, group.now, (group.id || "none") + "/", overview?.now?.compact || false);
  }
  if (!known || !work.length) element("small", now, known ? "Nothing is running." : "Not known");
  if (by === "project" && !data.projects.length) element("small", now, "No projects yet. A project appears when a Guardian has read its whole context or works on it.");
  const accounts = overview?.accounts || [];
  const workers = new Set(accounts.flatMap(group => (group.workers || []).map(account => account.tool + ":" + account.name)));
  const accountSection = element("section", folding(right, "accounts", "Accounts at work", known ? workers.size || "quiet" : "?", "muted"));
  accountsAtWork(accountSection, accounts);
  const groups = by === "project" ? [...data.projects, ...data.guardians] : [...data.guardians, ...data.projects];
  const quiet = groups.filter(group => quietIds.includes(groupId(group))).map(groupName);
  if (known && quiet.length) element("div", accountSection, "Quiet · " + quiet.join(", "), "rest");
  if (folded) view.append(limits);
  drawLimits(limits);
}

function childNavigation(list, id, page, amount) {
  const target = id + "/" + page;
  const node = button(list, target, null, () => choose(target), "split child-page");
  pageName(node, pageNames[page], amount ? [[amount, "muted", spokenCount(amount, countNouns[page])]] : []);
  if (target === selection) node.setAttribute("aria-current", "page");
}

function workProblems() {
  for (const issue of data.problems) {
    const target = projectById(issue.id)?.name || (issue.id && guardian(issue.id));
    element("div", view, "! " + [target, issue.message, issue.fix].filter(Boolean).join(" · "), "low");
  }
}

let markedPage = "all", menuOpen = false, folded, firstShown;

const closedContent = "details:not([open]) > :not(summary), details:not([open]) > :not(summary) *";
const pageFocus = () => find(folded ? "menu" : selection) || nav.querySelector("[aria-current]");

function restoreFocus(node) {
  if (node?.closest(".pack-row")?.hidden === true) node = packSearch;
  if (!node || node.closest(closedContent)) node = pageFocus();
  node?.focus({preventScroll:true});
}

function draw() {
  if (composingSearch) {
    drawPending = true;
    return;
  }
  drawPending = false;
  let focus = document.activeElement.dataset.id;
  const caret = focus === "pack-search" ? [packSearch.selectionStart, packSearch.selectionEnd] : null;
  const top = main.scrollTop, offset = nav.scrollTop;
  folded = narrow();
  firstShown = false;
  const [groupKey, page] = selection.split("/");
  const group = [...data.projects, ...data.guardians].find(g => groupId(g) === groupKey);
  if (!group && selection !== "all") {
    closePanel();
    selection = "all";
    focus = selection;
    setNotice("That selection is no longer available. Showing All work.");
  }
  remember();
  nav.replaceChildren();
  element("h1", nav, "Legion");
  // On a phone the page list is one line with the page you are on.
  const list = folded ? element("details", nav, null, "top menu") : nav;
  const summary = folded && element("summary", list);
  navigation(list, null);
  element("h2", list, "Projects");
  for (const project of data.projects) {
    navigation(list, project);
    const id = groupId(project);
    if (id !== groupKey || data.project?.id !== project.id || !projectView) continue;
    for (const [name, amount] of [["goals", projectView.goals_box.badge?.text], ["backlog", projectView.backlog.badge?.text], ["artifacts", artifacts?.count], ["history", historyPage?.badge?.text]]) {
      childNavigation(list, id, name, amount);
    }
  }
  element("h2", list, "Guardians");
  for (const guardian of data.guardians) {
    navigation(list, guardian);
    const id = groupId(guardian);
    if (id === groupKey && id === artifacts?.owner) childNavigation(list, id, "artifacts", artifacts.count);
  }
  const current = nav.querySelector("[aria-current]") || find(groupKey) || find("all");
  if (summary) {
    list.open = menuOpen;
    summary.dataset.id = "menu";
    summary.onclick = () => { menuOpen = !list.open; };
    summary.append(...[...current.childNodes].map(child => child.cloneNode(true)));
    summary.setAttribute("aria-label", current.getAttribute("aria-label"));
  }
  view.replaceChildren();
  view.className = "";
  packSearch = packCard = packEmpty = null;
  packRows = [];
  if (group && page) {
    workProblems();
    pageView(group, page);
  } else if (group) focusView(group);
  else allWork();
  if (opened && !showWorkPanel(find(opened))) focus = selection;
  if (focus) {
    restoreFocus(find(focus));
    if (caret && packSearch) packSearch.setSelectionRange(...caret);
  }
  main.scrollTop = top;
  nav.scrollTop = offset;
  if (current && current.dataset.id !== markedPage) {
    markedPage = current.dataset.id;
    current.scrollIntoView({block:"nearest", inline:"nearest"});
  }
}

document.addEventListener("keydown", event => {
  if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || event.isComposing || composingSearch || !data) return;
  const key = event.key;
  if (panel.open) {
    if (key === "Escape") {
      event.preventDefault();
      backPanel();
    } else if (key === "ArrowDown" || key === "ArrowUp") {
      event.preventDefault();
      panel.scrollBy(0, key === "ArrowDown" ? 65 : -65);
    }
    return;
  }
  if (packSearch) {
    if (key === "Escape" && packQuery) {
      event.preventDefault();
      packSearch.value = "";
      packSearch.oninput();
      return;
    }
    if (key !== "Escape" && document.activeElement === packSearch) {
      if (key === "ArrowDown") {
        event.preventDefault();
        packRows.find(([, row]) => !row.hidden)?.[2].focus();
      }
      return;
    }
    if (key === "ArrowUp" && document.activeElement === packRows.find(([, row]) => !row.hidden)?.[2]) {
      event.preventDefault();
      packSearch.focus();
      return;
    }
    if (key === "/") {
      event.preventDefault();
      packSearch.focus();
      return;
    }
  }
  if (key === "Escape" && selection !== "all") {
    choose(selection.includes("/") ? selection.split("/")[0] : "all");
    restoreFocus();
  }
  if (!key.startsWith("Arrow")) return;
  event.preventDefault();
  const active = document.activeElement;
  const current = active.closest(".pack-row")?.querySelector(".pack-open") || active;
  const openButton = `button:not(.pack-pin, .pack-tag, [hidden] *, ${closedContent})`;
  const buttons = [...document.querySelectorAll(`nav summary, nav ${openButton}, main summary, main ${openButton}`)];
  const index = buttons.indexOf(current);
  const column = current.closest(".grid > div, .cols > div");
  const row = current.closest(".goal-summary, .line");
  let next;
  if (index < 0) next = pageFocus();
  else if (key === "ArrowRight") next = nav.contains(current) ? main.querySelector("summary, " + openButton) : column?.nextElementSibling?.querySelector(openButton) || buttons[index+1];
  else if (key === "ArrowLeft") next = column?.previousElementSibling?.querySelector(openButton) || (row?.contains(buttons[index-1]) && buttons[index-1]) || pageFocus();
  else next = buttons[index + (key === "ArrowDown" ? 1 : -1)];
  next?.focus();
});

function request(path, bearer, options = {}) {
  return fetch(path, {headers:{Authorization:"Bearer " + bearer}, mode:"same-origin", credentials:"omit", redirect:"error", signal:AbortSignal.timeout(15000), ...options});
}

async function readLimits() {
  clearTimeout(quotaTimer);
  if (!key || document.hidden) return;
  for (const node of document.querySelectorAll(".quota-status")) node.textContent = quotaStatus();
  const now = Date.now();
  for (const node of document.querySelectorAll(".quota-countdown")) node.textContent = quotaCountdown(Number(node.dataset.resetAt), now);
  if (quotaReading) return;
  let delay = quotaDue - performance.now();
  if (delay > 0) {
    quotaTimer = setTimeout(readLimits, Math.min(delay, 30000));
    return;
  }
  quotaReading = true;
  const opening = attempt;
  delay = limitsInterval;
  try {
    const reply = await request("/dashboard/limits", key);
    if (reply.status === 202) {
      delay = 1000;
      return;
    }
    if (!reply.ok) throw new Error();
    const answer = await reply.json();
    if (attempt !== opening) return;
    quota = answer;
    quotaFailed = answer.failed;
  } catch {
    if (attempt === opening) quotaFailed = true;
  } finally {
    quotaReading = false;
    if (attempt === opening) {
      quotaDue = performance.now() + delay;
      const card = view.querySelector(".limits-place");
      if (delay === limitsInterval && card) {
        drawLimits(card);
        if (opened === "limits") showPanel(find("limits"));
      }
    }
    if (key && !document.hidden) quotaTimer = setTimeout(readLimits, attempt === opening ? Math.min(delay, 30000) : 0);
  }
}

function readPlace() {
  const childPlace = panelPath.findLast(item => item.place)?.place;
  return childPlace || openedProject || (selection && selection !== "all" ? selection.replace(/^project:/, "") : "");
}

function navigate() {
  changed = true;
  read();
}

// An open panel covers the page, so it carries the same words.
function updatePanelStatus() {
  const text = [$("#status").textContent, $("#notice").textContent].filter(Boolean).join(" ");
  if ($("#panel-status").textContent !== text) $("#panel-status").textContent = text;
}

function setStatus(text) {
  if ($("#status").textContent !== text) $("#status").textContent = text;
  updatePanelStatus();
}

function setNotice(text) {
  $("#notice").textContent = text;
  updatePanelStatus();
}

async function read() {
  clearTimeout(timer);
  if (!key || document.hidden || reading) return;
  reading = true;
  changed = false;
  const opening = attempt, started = performance.now();
  const id = readPlace();
  const current = () => opening === attempt && !changed && id === readPlace();
  let serviceMs = Infinity, retry;
  try {
    const reply = await request("/dashboard/view" + (id ? "?" + new URLSearchParams({place:id}) : ""), key);
    if (!current()) return;
    serviceMs = Number(reply.headers.get("Dashboard-Read-Ms") ?? Infinity);
    if (reply.status === 202) {
      retry = 300;
      return;
    }
    if (reply.status === 403) {
      key = null;
      forget();
      setStatus(restarted);
      return;
    }
    if (reply.status === 404) {
      closePanel();
      if (selection.startsWith("project:") || id.startsWith("guardian:")) selection = "all";
      remember();
      setNotice("This page is no longer available.");
      if (data) draw();
      changed = true;
      return;
    }
    if (!reply.ok) throw new Error();
    const answer = await reply.json();
    if (!current()) return;
    setStatus("");
    const snapshot = JSON.stringify({...answer.data, read_at:answer.data.read_at.slice(0, 16), display:answer.display});
    if (previous === snapshot && !pinFocus) {
      if (activeFile?.retry) readFile(activeFile);
      return;
    }
    data = answer.data;
    ({known, work:display = {}, project:projectView, history:historyPage, artifacts, roles, guardian_repairs:guardianRepairs, quiet:quietIds = [], needs:overviewNeeds, overview} = answer.display);
    work = (data.runs || []).map(run => ({...run, uid:"run:" + run.id, projects:run.project ? [run.project] : []}));
    for (const g of data.guardians) {
      for (const chat of g.conversations) work.push({...chat, uid:"chat:" + chat.session + ":" + chat.id, guardian:g.id});
    }
    workById = new Map(work.map(item => [item.uid, item]));
    const scrollToPin = pinFocus && document.activeElement.dataset.id === pinFocus;
    draw();
    if (scrollToPin) find(pinFocus)?.scrollIntoView({block:"nearest"});
    pinFocus = null;
    previous = snapshot;
  } catch {
    if (current()) setStatus("Read failed. " + stale + " " + silent);
  } finally {
    reading = false;
    const pause = Math.max(2000, 10 * Math.min(serviceMs, performance.now() - started));
    if (key && !document.hidden) timer = setTimeout(read, changed ? 0 : (retry ?? pause));
  }
}

async function openView() {
  const opening = new URLSearchParams(location.hash.slice(1));
  history.replaceState(null, "", location.pathname);
  const code = opening.get("code"), current = ++attempt;
  key = null;
  packQuery = "";
  quota = null;
  quotaDue = 0;
  quotaFailed = false;
  closePanel();
  setStatus(reopen);
  const asked = opening.has("code");
  // A new opening replaces what the tab kept, also when its code is refused.
  if (asked) forget();
  let tab = asked ? null : recall();
  if (asked) {
    try {
      const reply = await request("/dashboard/key", code);
      if (!reply.ok) return;
      const grant = await reply.json();
      if (current !== attempt) return;
      tab = {key:grant.key, by:opening.get("by") === "guardian" ? "guardian" : "project", selection:opening.has("project") ? "project:" + opening.get("project") : "all"};
    } catch {
      return;
    }
  }
  if (!tab) return;
  ({key, by, selection} = tab);
  const place = asked ? opening.get("place") : null;
  const file = place?.match(/^([^/]+)\/artifacts\/(docs|[^/]+)\/([\s\S]+)$/);
  if (file && (file[2] === "docs" || !file[3].includes("/"))) {
    const [, owner, group, path] = file;
    const shelf = owner + "/artifacts";
    const documents = group === "docs";
    selection = (documents || !owner.startsWith("guardian:") ? "project:" : "") + shelf;
    opened = (documents ? "documents:" : "pack:") + shelf + "/" + group;
    if (documents && path.includes("/")) opened += "/" + path.split("/")[0];
    panelPath.push({id:"file:" + place});
  }
  previous = null;
  remember();
  setStatus("Loading…");
  navigate();
  readLimits();
}

document.addEventListener("visibilitychange", read);
document.addEventListener("visibilitychange", readLimits);
window.addEventListener("hashchange", openView);
openView();
