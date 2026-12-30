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
let by, selection, opened, openedProject, returnTo, data, work, known, display, projectView, historyPage, artifacts, activeFile, roles, guardianRepairs, quietIds, previous;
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
let folds = {};
try { folds = JSON.parse(localStorage.getItem(foldsKey)) || {}; } catch {}

// On a phone a section folds under a line with its name and its number. Wider windows get the parent back.
function folding(parent, id, name, value, role, first = false) {
  if (!narrow()) return parent;
  const key = selection + "|" + id;
  const box = element("details", parent, null, id === "needs-you" ? "fold need" : "fold");
  box.open = folds[key] ?? (id === "needs-you" || first && !firstShown);
  firstShown ||= first;
  const summary = element("summary", box, name);
  summary.dataset.id = "fold:" + id;
  element("i", summary, value, role);
  summary.onclick = () => {
    folds[key] = !box.open;
    try { localStorage.setItem(foldsKey, JSON.stringify(folds)); } catch {}
  };
  return box;
}

// What a closed section of work says, and whether something runs in it.
function workValue(items, amountWaiting = 0) {
  const running = items.filter(item => !item.session && active(item)).length;
  if (running) return [running + " running", "running", true];
  if (amountWaiting) return [needsText(amountWaiting), "owner"];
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
  if (id === selection) {
    node.setAttribute("aria-current", "page");
    here = [name, counts];
  }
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
    showPanel(node);
    if (readPlace() !== before) navigate();
  }, style);
  node.render = render;
  return node;
}

function showPanel(node) {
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
  const focus = find(returnTo) || find(opened) || find(selection);
  releaseFileCopy(activeFile);
  opened = openedProject = returnTo = activeFile = null;
  panelPath.length = 0;
  details.replaceChildren();
  filterPacks();
  (focus?.closest(".pack-row")?.hidden === true ? packSearch : focus)?.focus({preventScroll:true});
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
  if (Number.isFinite(width) && width > 0) panel.style.setProperty("--preferred-panel-width", width + "px");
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
  panel.style.setProperty("--preferred-panel-width", (panelDrag.width + panelDrag.x - event.clientX) + "px");
};
panelEdge.onlostpointercapture = event => {
  if (event.pointerId !== panelDrag?.id) return;
  if (panelDrag.moved && panel.open) {
    const width = panel.getBoundingClientRect().width;
    panel.style.setProperty("--preferred-panel-width", width + "px");
    try { localStorage.setItem(panelWidthKey, String(width)); } catch {}
  }
  panelDrag = null;
  panel.classList.remove("resizing");
};
panelEdge.ondblclick = () => {
  panel.style.removeProperty("--preferred-panel-width");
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
  card.onclick = event => { if (!event.target.closest("button, hr, .story-preview") && getSelection()?.isCollapsed) open.click(); };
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

function workCard(parent, item, hideGuardian = false, overview = false) {
  const {label, color, endLabel, endColor, kind, kindNote, kindColor, note, noteColor, age, runKind} = display[item.uid];
  const line = split(parent, itemTitle(item), overview && endLabel ? endLabel : label, overview && endColor ? endColor : color, true);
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

function workRows(card, items, prefix, hideGuardian = false, overview = false) {
  for (const item of items) {
    const row = opener(card, prefix + "/" + item.uid, null, () => workPanel(item), "work", item.task_key ? project(item.project)?.id : null);
    workCard(row, item, hideGuardian, overview);
  }
  if (!items.length) element("div", card, known ? "No work" : "Not known", "muted");
}

function windowCard(parent, item) {
  const {label, color, waits, waitsColor} = display[item.uid];
  const name = split(parent, itemTitle(item), label, color, true).firstChild;
  name.append(" · ");
  element("i", name, guardian(item.guardian), "guardian");
  if (waits) element("div", parent, waits, waitsColor);
}

function storyCard(parent, item) {
  const {storyAge} = display[item.uid];
  const line = element("span", parent, null, "split");
  element("i", element("span", line, "Story · ", "muted"), guardian(item.guardian), "guardian");
  element("span", line, storyAge, "muted");
  element("div", parent, item.story, "story");
}

// A project's Now: the newest story, the windows and the runs, with a line between those that have rows.
function nowBlocks(parent, items, box, storyClass = "work story-preview") {
  const windows = items.filter(item => item.session);
  // The times are UTC text to the microsecond. Without the Z they sort as text. Equal times keep their order, as in the terminal.
  const told = windows.filter(item => item.story).sort((a, b) => { const x = a.story_at.slice(0, -1), y = b.story_at.slice(0, -1); return x < y ? 1 : x > y ? -1 : 0; })[0];
  const blocks = [
    told ? [() => storyCard(element("div", parent, null, storyClass), told)] : [],
    windows.map(item => () => windowCard(box(item.uid, item, "work window"), item)),
    items.filter(item => !item.session).map(item => () => workCard(box(item.uid, item, "work"), item)),
  ];
  blocks.filter(block => block.length).forEach((block, index) => {
    if (index) element("hr", parent);
    for (const draw of block) draw();
  });
  if (!items.length) element("div", parent, known ? "No work" : "Not known", "muted");
}

function nowWidget(parent, items) {
  const card = widget(folding(parent, "now", "Now", ...workValue(items)), "now", "Now", () => {
    title("Now", known || items.length ? count(items.length, "item") : "Not known");
    nowBlocks(details, items, () => element("div", details, null, "tile"), "tile");
  });
  card.className = "now";
  if (items.length || known) element("span", card.querySelector("h2"), String(items.length), "muted");
  nowBlocks(card, items, (id, item, style) => opener(card, "now/" + id, null, () => workPanel(item), style, item.task_key ? project(item.project)?.id : null));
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

function needsWidget(parent, group, overview = false) {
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
    split(row, need.text, overview && need.chat_closed ? "chat closed · " + age : age, "muted");
    element("span", row, needWhere(need, !group?.path, !group || !!group.path, !overview), "meta");
  }
  if (quiet) element("div", card, "Nothing needs you", "quiet");
  if (older.length) {
    const text = count(older.length, "older line");
    opener(card, "older", text, () => needsPanel(text, older), "row muted");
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
  const line = split(node, task.id + " " + task.title, task.status, roles[task.status]);
  if (selected === task.id) line.firstChild.className = "selected";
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
    showPanel({render, file});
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
      : headingPanel && row.id ? button(card, id, null, () => { heading.querySelector("button").click(); returnTo = id; }, style)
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
    packCard?.closest("details")?.setAttribute("open", "");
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
    const node = opener(row, "pack:" + pack.address, null, () => packPanel(pack), "row");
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
    element("h2", card, day.label);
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
    const row = opener(card, "account:" + account, null, () => {
      const all = work.filter(item => item.account === account);
      title("Account", account);
      const total = element("div", details, null, "total");
      element("b", total, all.length, "big running");
      element("span", total, "pieces of work now", "muted");
      for (const p of [...data.projects, null]) {
        const group = all.filter(item => inProject(item, p));
        if (!group.length) continue;
        element("div", details, p?.name || "No project", "label project");
        for (const item of group) workCard(element("div", details, null, "tile"), item);
      }
    }, "row");
    split(row, account, count(items.filter(item => item.account === account).length, "item"), "running");
  }
  if (!items.length) element("div", card, known ? "No work" : "Not known", "muted");
}

function columns(all = false) {
  const grid = element("div", view, null, all ? "grid all" : "grid");
  return {left:element("div", grid), right:element("div", grid)};
}

function focusView(group) {
  const items = shownFor(group);
  const head = element("header", view);
  const name = element("div", head);
  element("b", name, group.name, group.path ? "project" : "guardian");
  const amountWaiting = waiting(group);
  if (amountWaiting) element("span", name, needsText(amountWaiting), "pill owner");
  if (group.path) {
    const projectDetails = data.project?.id === group.id && projectView;
    for (const box of projectDetails?.top || []) projectCard(view, box);
    const {left, right} = columns();
    needsWidget(left, group);
    nowWidget(left, items);
    inboxWidget(left, group);
    if (!projectDetails) return void element("div", right, roadmapStatus(group.id), "muted");
    projectCard(right, projectDetails.milestone);
  } else {
    if (guardianRepairs.ids?.includes(group.id)) element("div", head, guardianRepairs.detail, "muted");
    const {left, right} = columns();
    const projects = [...data.projects, null].filter(p => items.some(item => inProject(item, p)));
    const closing = items.filter(toClose).length;
    element("div", head, known || items.length ? (items.length - closing) + " running or open · " + closing + " to close · " + count(projects.filter(Boolean).length, "project") : "Not known", "muted");
    needsWidget(left, group);
    for (const p of projects) {
      const rows = items.filter(item => inProject(item, p));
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
  const name = element("b", parent, "● " + subscription.name);
  if (subscription.color) name.style.color = subscription.color;
  if (subscription.blocked) {
    const blocked = subscription.blocked;
    const when = element("div", parent, null, "quota-when muted");
    element("span", when, blocked.out, blocked.role);
    when.append(blocked.until + " ");
    showQuotaCountdown(when, blocked.reset_at);
  }
  if (expanded) {
    for (const mate of subscription.mates) element("div", parent, "↳ " + mate, "quota-mate meta");
  }
  if (subscription.status) element("div", parent, subscription.status, "meta");
  if (expanded && subscription.reason) element("div", parent, subscription.reason, "meta");
  for (const fact of [...subscription.windows, subscription.paid].filter(Boolean)) {
    const line = element("div", parent, null, "quota-line muted");
    element("span", line, fact.label);
    if (fact.percent !== null) progress(line, fact.percent, 100, fact.role);
    const warning = fact.role === "low" || fact.role === "empty";
    element(fact.percent === null ? "span" : "b", line, fact.text + (warning ? " !" : ""), "quota-value " + fact.role);
    if (fact.reset_at) {
      const when = element("div", line, null, "quota-when");
      showQuotaCountdown(when, fact.reset_at);
      when.append(" · " + fact.reset);
    } else if (fact.reset_note) {
      element("div", line, fact.reset_note, "quota-when");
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

function drawLimits(counts) {
  const old = counts.nextElementSibling;
  const focused = old?.classList.contains("quota") && old.contains(document.activeElement) && document.activeElement.dataset.id;
  if (old?.classList.contains("quota")) old.remove();
  const subscriptions = quota?.subscriptions;
  if (subscriptions?.length === 0 && !quotaFailed) {
    if (opened === "limits") closePanel();
    if (focused) counts.querySelector("button").focus({preventScroll:true});
    return;
  }
  const place = folding(view, "limits", "Limits", ...lowestLimit(subscriptions));
  const card = widget(place, "limits", "Limits", () => {
    title("Limits", "What is left on each account");
    element("div", details, quotaStatus(), "meta quota-status");
    for (const subscription of subscriptions || []) quotaBlock(element("div", details, null, "tile quota-tile"), subscription, true);
  });
  card.className = "quota";
  if (place !== view) place.classList.add("quota");
  counts.after(place === view ? card : place);
  // On a phone the heading is folded away, so the age and a failed read stand in the section.
  element("span", place === view ? card.querySelector("h2") : card, quotaStatus(), "quiet quota-status");
  const blocks = element("div", card, null, "quota-blocks");
  for (const subscription of subscriptions || []) quotaBlock(element("div", blocks), subscription, false);
  if (focused) find(focused)?.focus({preventScroll:true});
}

function allWork() {
  const counts = element("div", view, null, "counts");
  const amount = waiting(null);
  const needs = () => needsPanel(needsText(amount), data.needs.filter(need => !need.older));
  const first = opener(counts, "needs", null, needs);
  element("b", first, amount);
  first.append("needs you");
  function counter(label, items) {
    const node = opener(counts, label, null, () => workList(label, items));
    element("b", node, known || items.length ? items.length : "Not known");
    node.append(label);
  }
  counter("running", work.filter(active));
  counter("to close", work.filter(toClose));
  drawLimits(counts);
  needsWidget(view, null, true);
  if (!data.letters || data.letters.length) inboxWidget(view);
  const {left, right} = columns(true);
  let index = 0;
  for (const group of by === "project" ? data.projects : data.guardians) {
    const items = workFor(group).filter(listed), amountWaiting = waiting(group);
    if (!items.length && !amountWaiting) continue;
    const id = groupId(group);
    const [value, role, running] = workValue(items, amountWaiting);
    const column = !narrow() && index++ % 2 ? right : left;
    const card = element("section", folding(column, "card:" + id, groupName(group), value, role, running));
    card.onclick = event => { if (!event.target.closest("button")) choose(id); };
    const open = button(card, "card:" + id, null, () => choose(id));
    const line = split(open, groupName(group), amountWaiting ? needsText(amountWaiting) : "", "owner", true);
    line.firstChild.className = "group " + (group.path ? "project" : "guardian");
    if (group.path) {
      element("span", open, heading(group), "muted");
      if (group.under_work) element("span", open, "Under work", "running");
    }
    workRows(card, items, id, false, true);
  }
  const none = work.filter(item => !item.projects.length && listed(item));
  if (none.length && by === "project") {
    const card = widget(folding(narrow() ? left : right, "none", "No project", ...workValue(none)), "none", "No project", () => workList("No project", none));
    workRows(card, none, "none", false, true);
  }
  const groups = by === "project" ? [...data.projects, ...data.guardians] : [...data.guardians, ...data.projects];
  const quiet = groups.filter(group => quietIds.includes(groupId(group))).map(groupName);
  if (quiet.length) element("section", right, (known ? "Quiet · " : "Not known · ") + quiet.join(", "), "muted");
  if (!data.projects.length && by === "project") element("div", left, "No projects yet. A project appears when a Guardian has read its whole context or works on it.", "muted");
  if (!work.length && known) element("div", left, "Nothing is running.", "muted");
}

function childNavigation(list, id, page, amount) {
  const target = id + "/" + page;
  const node = button(list, target, pageNames[page], () => choose(target), "split child-page");
  if (amount) element("small", node, amount, "muted");
  if (target === selection) {
    node.setAttribute("aria-current", "page");
    here = [pageNames[page], amount ? [[amount, "muted"]] : []];
  }
}

let markedPage = "all", menuOpen = false, folded, firstShown, here;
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
  if (summary) {
    list.open = menuOpen;
    summary.dataset.id = "menu";
    summary.onclick = () => { menuOpen = !list.open; };
    pageName(summary, ...here);
    // A page chosen in the list closes it, so the keyboard goes to its line.
    if (!menuOpen && find(focus)?.parentElement === list) focus = "menu";
  }
  view.replaceChildren();
  packSearch = packCard = packEmpty = null;
  packRows = [];
  for (const issue of data.problems) {
    const target = projectById(issue.id)?.name || (issue.id && guardian(issue.id));
    element("div", view, "! " + [target, issue.message, issue.fix].filter(Boolean).join(" · "), "low");
  }
  if (group && page) pageView(group, page);
  else if (group) focusView(group);
  else allWork();
  if (opened && !showWorkPanel(find(opened))) focus = selection;
  if (focus) {
    const node = find(focus) || find(selection);
    (node.closest(".pack-row")?.hidden === true ? packSearch : node).focus({preventScroll:true});
    if (caret && packSearch) packSearch.setSelectionRange(...caret);
  }
  main.scrollTop = top;
  nav.scrollTop = offset;
  const current = nav.querySelector("[aria-current]");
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
    find(selection).focus();
  }
  if (!key.startsWith("Arrow")) return;
  event.preventDefault();
  const active = document.activeElement;
  const current = active.closest(".pack-row")?.querySelector(".row") || active;
  const openButton = "button:not(.pack-pin, .pack-tag, [hidden] *, details:not([open]) > :not(summary), details:not([open]) > :not(summary) *)";
  const buttons = [...document.querySelectorAll(`nav summary, nav ${openButton}, main summary, main ${openButton}`)];
  const index = buttons.indexOf(current);
  const column = current.closest(".grid > div");
  const row = current.closest(".counts, .goal-summary");
  let next;
  if (index < 0) next = find(selection);
  else if (key === "ArrowRight") next = nav.contains(current) ? main.querySelector("summary, " + openButton) : column?.nextElementSibling?.querySelector(openButton) || buttons[index+1];
  else if (key === "ArrowLeft") next = column?.previousElementSibling?.querySelector(openButton) || (row?.contains(buttons[index-1]) && buttons[index-1]) || find(selection);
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
      const counts = view.querySelector(".counts");
      if (delay === limitsInterval && counts) {
        drawLimits(counts);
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
    ({known, work:display = {}, project:projectView, history:historyPage, artifacts, roles, guardian_repairs:guardianRepairs, quiet:quietIds = []} = answer.display);
    work = (data.runs || []).map(run => ({...run, uid:"run:" + run.id, projects:run.project ? [run.project] : []}));
    for (const g of data.guardians) {
      for (const chat of g.conversations) work.push({...chat, uid:"chat:" + chat.session + ":" + chat.id, guardian:g.id});
    }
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
