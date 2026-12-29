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
let by, selection, opened, openedProject, returnTo, data, work, known, display, projectView, roles, guardianRepairs, quietIds, previous;
const panelPath = [];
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
  const repair = !group.path && guardianRepairs.ids.includes(group.id);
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
const itemTitle = item => item.title || (item.session ? "Untitled conversation" : item.id);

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

function choose(id) {
  selection = id;
  $("#notice").textContent = "";
  main.scrollTop = 0;
  draw();
  navigate();
}

function navigation(group) {
  const id = groupId(group), n = shownFor(group).length, amountWaiting = waiting(group);
  const node = button(nav, id, group ? groupName(group) : "All work", () => choose(id), "split");
  if (id === selection) node.setAttribute("aria-current", "page");
  const amount = known || n ? String(n) : "Not known";
  if (amountWaiting) element("small", node, amount + " · " + needsText(amountWaiting), "owner");
  else if (n || !known) element("small", node, amount, underWork(group, workFor(group)) ? "running" : "muted");
  else if (!underWork(group, workFor(group))) node.classList.add("quiet");
}

// A panel follows its opener across readings, including when rows change order.
function opener(parent, id, text, render, style, projectId) {
  const node = button(parent, id, text, () => {
    const before = readPlace();
    opened = id;
    openedProject = projectId;
    panelPath.length = 0;
    showPanel(node);
    if (readPlace() !== before) navigate();
  }, style);
  node.render = render;
  return node;
}

function showPanel(node) {
  const scroll = panel.open ? panel.scrollTop : 0;
  details.replaceChildren();
  node.render();
  if (panel.open && !panel.contains(document.activeElement)) $("#close").focus({preventScroll:true});
  if (!panel.open) panel.showModal();
  panel.scrollTop = scroll;
}

function closePanel() {
  const before = readPlace();
  if (panel.open) panel.close();
  (find(returnTo) || find(opened))?.focus({preventScroll:true});
  opened = openedProject = returnTo = null;
  panelPath.length = 0;
  details.replaceChildren();
  if (readPlace() !== before) navigate();
}

function backPanel() {
  if (!panelPath.length) return closePanel();
  const from = panelPath.pop();
  panel.scrollTop = 0;
  showWorkPanel(find(opened));
  find("detail:" + from)?.focus({preventScroll:true});
  navigate();
}

$("#close").onclick = backPanel;
panel.oncancel = event => { event.preventDefault(); backPanel(); };
panel.onclose = () => { if (!panel.open && opened) closePanel(); };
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

function title(label, text) {
  element("h2", details, label);
  element("h3", details, text).id = "title";
}

function widget(parent, id, text, render, context) {
  const card = element("section", parent);
  const header = element("h2", card);
  const open = opener(header, id, text, render, undefined, context);
  card.onclick = event => { if (!event.target.closest("button, hr") && getSelection()?.isCollapsed) open.click(); };
  return card;
}

function workCard(parent, item, hideGuardian = false, overview = false) {
  const {label, color, endLabel, endColor, kind, note, noteColor, age} = display[item.uid];
  split(parent, itemTitle(item), overview && endLabel ? endLabel : label, overview && endColor ? endColor : color, true);
  if (item.intent) element("span", parent, item.intent, "reason");
  if (note) element("div", parent, note, noteColor || "reason");
  const meta = element("span", parent, null, "meta");
  if (item.session && hideGuardian) meta.append(kind);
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
  const {story, storyAge} = display[item.uid];
  const line = element("span", parent, null, "split");
  element("i", element("span", line, "Story · ", "muted"), guardian(item.guardian), "guardian");
  element("span", line, storyAge, "muted");
  element("div", parent, story.join("\n"), "story");
}

// A project's Now: the newest story, the windows and the runs, with a line between those that have rows.
function nowBlocks(parent, items, box) {
  const windows = items.filter(item => item.session);
  // The times are UTC text to the microsecond. Without the Z they sort as text. Equal times keep their order, as in the terminal.
  const told = windows.filter(item => display[item.uid].story.length).sort((a, b) => { const x = a.story_at.slice(0, -1), y = b.story_at.slice(0, -1); return x < y ? 1 : x > y ? -1 : 0; })[0];
  const blocks = [
    told ? [() => storyCard(box("story:" + told.uid, told, "work"), told)] : [],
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
  const card = widget(parent, "now", "Now", () => {
    title("Now", known || items.length ? count(items.length, "item") : "Not known");
    nowBlocks(details, items, () => element("div", details, null, "tile"));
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
  title(item.session ? "Conversation" : "Work", item.title || (item.session ? "Untitled conversation" : item.id));
  if (item.intent) element("div", details, item.intent, "reason");
  if (item.session) {
    const {label, color, story, storyAge, reasons} = display[item.uid];
    element("div", details, label, color);
    if (story.length) element("div", details, "Story · " + storyAge, "label");
    for (const line of story) element("div", details, line, "reason");
    for (const reason of reasons) {
      element("div", details, reason.title, reason.color);
      for (const text of reason.items) element("div", details, text, "reason");
    }
  }
  if (!item.session) {
    const began = item.started || item.requested;
    const timed = active(item) || item.ended;
    if (timed) {
      const elapsed = display[item.uid].elapsed;
      const total = element("div", details, null, "total");
      element("b", total, elapsed + " min", "big running");
      element("span", total, item.expected_minutes ? "of " + item.expected_minutes + " expected" : "No estimate", "muted");
      progress(details, elapsed, item.expected_minutes, "running");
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
  description(details, taskMilestone?.description);
  for (const task of taskMilestone?.tasks || []) taskRow(details, task, item.task_key.split("/")[1]);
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
  const card = widget(parent, "inbox", "Inbox", render);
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
  const card = widget(parent, "needs-you", "Needs you", () => needsPanel(needsText(amount), needs));
  if (amount) element("span", card.querySelector("h2"), amount, "owner");
  for (const need of needs) {
    const row = opener(card, "need:" + need.id, null, () => needsPanel(need.text, [need]), "row");
    const age = display["need:" + need.id].age;
    split(row, need.text, overview && need.chat_closed ? "chat closed · " + age : age, "muted");
    element("span", row, needWhere(need, !group?.path, !group || !!group.path, !overview), "meta");
  }
  if (!needs.length) element("div", card, "Nothing needs you", "muted");
  if (older.length) {
    const text = count(older.length, "older line");
    opener(card, "older", text, () => needsPanel(text, older), "row muted");
  }
}

function description(parent, text) {
  if (text) element("div", parent, text, "description muted");
}

function taskKey(task) {
  return "task:" + task.goalId + "/" + task.milestoneId + "/" + task.id;
}

function childOpener(parent, id, text) {
  return button(parent, "detail:" + id, text, () => {
    panelPath.push(id);
    panel.scrollTop = 0;
    showWorkPanel(find(opened));
    navigate();
  }, "work-detail");
}

function taskRow(parent, task, selected) {
  const row = element("div", parent, null, "row");
  const node = childOpener(row, taskKey(task), null);
  const line = split(node, task.id + " " + task.title, task.status, roles[task.status]);
  if (selected === task.id) line.firstChild.className = "selected";
  description(row, task.description);
  description(row, task.pauseNote);
  if (task.status === "waiting") element("div", row, task.waitingOn, "owner");
}

function milestoneKey(item) {
  return "milestone:" + item.goalId + "/" + item.id;
}

function showWorkPanel(root) {
  if (panelPath.length) {
    const id = panelPath.at(-1), roadmap = data.project?.roadmap;
    for (const goal of [null, ...(projectView?.goals || []).map(item => item.goal)]) {
      for (const milestone of (goal ? goal.milestones : roadmap?.milestones) || []) {
        if (milestone.status === "dropped") continue;
        if (milestoneKey(milestone) === id) return showPanel({render: () => milestonePanel(goal, milestone)});
        const task = milestone.tasks?.find(task => taskKey(task) === id);
        if (task) return showPanel({render: () => taskPanel(task)});
      }
    }
    const task = roadmap?.tasks.find(task => taskKey(task) === id);
    if (task) return showPanel({render: () => taskPanel(task)});
    closePanel();
    $("#notice").textContent = "That item is no longer available.";
    return;
  }
  showPanel(root);
}

function ownerWords(id) {
  const words = projectView?.opened_words;
  if (words?.id !== id || readPlace() !== data.project.id + "/goals/" + id) return;
  if (words.error) element("div", details, words.error, "muted");
  else {
    element("div", details, "Owner’s words", "label");
    element("div", details, words.text, "reason");
  }
}

function closingRows(parent, milestone) {
  for (const row of projectView?.closing?.[milestoneKey(milestone)] || []) {
    const block = element("div", parent, null, "row");
    split(block, row.label.text, row.value.text, row.value.role);
    for (const note of row.notes) description(block, note.text);
  }
}

function taskPanel(task) {
  title("Task", task.title);
  split(details, task.id, task.status, roles[task.status]);
  description(details, task.description);
  description(details, task.pauseNote);
  if (task.status === "waiting") element("div", details, task.waitingOn, "owner");
  if (task.result) element("div", details, task.result, "reason");
  ownerWords(taskKey(task));
}

function goalPanel({goal, steps, notes, badge}) {
  title(badge.text ? "Goal · " + badge.text : "Goal", goal.title);
  element("div", details, goal.status, roles[goal.status]);
  description(details, goal.description);
  description(details, goal.pauseNote);
  for (const cell of notes) {
    if (cell.progress != null) progress(details, cell.progress, 1, cell.role);
    else element("div", details, cell.text, cell.role === "muted" ? "meta" : cell.role);
  }
  ownerWords("goal:" + goal.id);
  if (!steps.length) return;
  const line = element("ol", details);
  for (const {id, label, value, notes, stage} of steps) {
    const milestone = goal.milestones?.find(item => milestoneKey(item) === id);
    const row = milestone ? element("li", line, null, stage) : timeline(line, label.text, value.text, stage, value.role);
    if (milestone) split(milestone.status === "dropped" ? row : childOpener(row, id, null), label.text, value.text, value.role);
    for (const note of notes) element("div", row, note.text, note.role);
    if (milestone?.status === "dropped") continue;
    for (const task of milestone?.tasks || []) taskRow(row, task);
    if (milestone) closingRows(row, milestone);
  }
}

function milestonePanel(goal, milestone) {
  title("Milestone", milestone.title);
  const closing = projectView?.closing?.[milestoneKey(milestone)]?.find(row => row.value.text === "now");
  const state = closing ? [milestone.status === "paused" || milestone.status === "waiting" ? milestone.status : "", "closing", closing.label.text].filter(Boolean).join(" · ") : milestone.status;
  element("div", details, state, roles[milestone.status]);
  if (milestone.status === "dropped") {
    description(details, milestone.result);
    ownerWords(milestoneKey(milestone));
    return;
  }
  description(details, milestone.description);
  description(details, milestone.pauseNote);
  const tasks = (milestone.tasks || []).filter(task => task.status !== "dropped");
  const done = tasks.filter(task => task.status === "done").length;
  split(element("div", details, null, "label"), goal ? "Goal · " + goal.title : "On its own", tasks.length ? done + " of " + tasks.length : "", roles[milestone.status]);
  progress(details, done, tasks.length);
  if (milestone.status === "waiting") element("div", details, milestone.waitingOn, "owner");
  ownerWords(milestoneKey(milestone));
  for (const task of milestone.tasks || []) taskRow(details, task);
  closingRows(details, milestone);
}

function projectCard(parent, box, rowPanel, headingPanel) {
  const card = headingPanel ? widget(parent, box.id, box.title.text, headingPanel, box.context) : element("section", parent);
  card.className = box.timeline ? "goal-summary" : "project-box";
  const heading = card.querySelector("h2") || element("h2", card, box.title.text);
  if (box.badge.text) element("span", heading, box.badge.text, box.badge.role || "muted");
  for (const cell of box.intro) {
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
      element("b", node, step.label.text).title = step.label.text;
      element("span", node, step.value.text, "state " + step.value.role);
    }
  }
  for (const row of [...(box.timeline ? [] : box.rows), ...(box.footer ? [box.footer] : [])]) {
    const id = box.id === "also-in-work" ? row.id : box.id + ":" + row.id;
    const style = "row " + (row.label.role || "");
    const render = rowPanel?.(row);
    const node = row.target ? button(card, id, null, () => choose(row.target), style)
      : render ? opener(card, id, null, render, style, row.context)
      : headingPanel && row.id ? button(card, id, null, () => { heading.querySelector("button").click(); returnTo = id; }, style)
      : element("div", card, null, style);
    split(node, row.label.text, row.value.text, row.value.role);
    for (const note of row.notes) element("div", node, note.text.trimStart(), "description " + (note.role || "muted"));
  }
}

function pageView(group, page) {
  element("b", element("header", view), group.name + " › " + (page === "goals" ? "Goals" : "Backlog"), "project");
  if (data.project?.id !== group.id || !projectView) return;
  const {goals, goals_box, on_its_own, backlog} = projectView;
  const {roadmap, backlog_items} = data.project;
  if (page === "backlog") {
    projectCard(view, backlog, row => {
      const item = backlog_items.find(item => "backlog:" + item.id === row.id);
      if (!item) return;
      return () => {
        title("Backlog · " + row.value.text, item.title);
        element("div", details, item.reason, "reason");
      };
    });
    return;
  }
  const {left, right} = columns();
  projectCard(left, goals_box, row => goalOpener(goals, row.id));
  projectCard(right, on_its_own, row => {
    const milestone = roadmap.milestones.find(item => milestoneKey(item) === row.id);
    if (milestone) return () => milestonePanel(null, milestone);
    const task = roadmap.tasks.find(item => taskKey(item) === row.id);
    if (task) return () => taskPanel(task);
  });
}

function goalOpener(goals, id) {
  const goal = goals.find(goal => goal.row.id === id);
  if (goal) return () => goalPanel(goal);
}

function accountWidget(parent, items) {
  const card = widget(parent, "accounts", "Accounts at work", () => workList("Accounts at work", items));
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
    if (projectDetails) {
      const {goals, top} = projectDetails;
      for (const box of top) {
        const goal = goals.find(goal => goal.row.id === box.id);
        projectCard(view, box, row => {
          if (!goal) return goalOpener(goals, row.id);
          const milestone = goal.goal.milestones?.find(item => milestoneKey(item) === row.id);
          if (milestone) return () => milestonePanel(goal.goal, milestone);
        }, goal && (() => goalPanel(goal)));
      }
    }
    const {left, right} = columns();
    needsWidget(left, group);
    nowWidget(left, items);
    inboxWidget(left, group);
    if (!projectDetails) return void element("div", right, roadmapStatus(group.id), "muted");
    const {goals, milestone} = projectDetails;
    const lead = goals.find(goal => goal.row.id === projectDetails.top[0].id);
    const current = lead?.goal.milestones?.find(item => milestoneKey(item) === milestone.id);
    projectCard(right, milestone, row => {
      const task = current?.tasks?.find(item => taskKey(item) === row.id);
      if (task) return () => taskPanel(task);
    }, current && (() => milestonePanel(lead.goal, current)));
  } else {
    if (guardianRepairs.ids.includes(group.id)) element("div", head, guardianRepairs.detail, "muted");
    const {left, right} = columns();
    const projects = [...data.projects, null].filter(p => items.some(item => inProject(item, p)));
    const closing = items.filter(toClose).length;
    element("div", head, known || items.length ? (items.length - closing) + " running or open · " + closing + " to close · " + count(projects.filter(Boolean).length, "project") : "Not known", "muted");
    needsWidget(left, group);
    for (const p of projects) {
      const rows = items.filter(item => inProject(item, p));
      const id = "group:" + (p?.id || "");
      const card = widget(left, id, null, () => workList(open.textContent, rows));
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
    element(fact.percent === null ? "span" : "b", line, fact.text, "quota-value " + fact.role);
    if (fact.reset_at) {
      const when = element("div", line, null, "quota-when");
      showQuotaCountdown(when, fact.reset_at);
      when.append(" · " + fact.reset);
    } else if (fact.reset_note) {
      element("div", line, fact.reset_note, "quota-when");
    }
  }
}

function drawLimits(counts) {
  const old = counts.nextElementSibling;
  const focused = old?.classList.contains("quota") && old.contains(document.activeElement);
  if (old?.classList.contains("quota")) old.remove();
  const subscriptions = quota?.subscriptions;
  if (subscriptions?.length === 0 && !quotaFailed) {
    if (opened === "limits") closePanel();
    if (focused) counts.querySelector("button").focus({preventScroll:true});
    return;
  }
  const card = widget(view, "limits", "Limits", () => {
    title("Limits", "What is left on each account");
    element("div", details, quotaStatus(), "meta quota-status");
    for (const subscription of subscriptions || []) quotaBlock(element("div", details, null, "tile quota-tile"), subscription, true);
  });
  card.className = "quota";
  counts.after(card);
  const header = card.querySelector("h2");
  header.classList.add("split");
  element("span", header, quotaStatus(), "quota-status");
  const blocks = element("div", card, null, "quota-blocks");
  for (const subscription of subscriptions || []) quotaBlock(element("div", blocks), subscription, false);
  if (focused) find("limits").focus({preventScroll:true});
}

function allWork() {
  const counts = element("div", view, null, "counts");
  const amount = waiting(null);
  const needs = () => needsPanel(needsText(amount), data.needs.filter(need => !need.older));
  const first = opener(counts, "needs", null, needs, amount ? "attention" : "");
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
  if (data.needs.length) needsWidget(view, null, true);
  if (!data.letters || data.letters.length) inboxWidget(view);
  const {left, right} = columns(true);
  let index = 0;
  for (const group of by === "project" ? data.projects : data.guardians) {
    const items = workFor(group).filter(listed), amountWaiting = waiting(group);
    if (!items.length && !amountWaiting) continue;
    const id = groupId(group);
    const card = element("section", index++ % 2 ? right : left);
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
    const card = widget(right, "none", "No project", () => workList("No project", none));
    workRows(card, none, "none", false, true);
  }
  const groups = by === "project" ? [...data.projects, ...data.guardians] : [...data.guardians, ...data.projects];
  const quiet = groups.filter(group => quietIds.includes(groupId(group))).map(groupName);
  if (quiet.length) element("section", right, (known ? "Quiet · " : "Not known · ") + quiet.join(", "), "muted");
  if (!data.projects.length && by === "project") element("div", left, "No projects yet. A project appears when a Guardian has read its whole context or works on it.", "muted");
  if (!work.length && known) element("div", left, "Nothing is running.", "muted");
}

function draw() {
  let focus = document.activeElement.dataset.id;
  const top = main.scrollTop, offset = nav.scrollTop;
  const [groupKey, page] = selection.split("/");
  const group = [...data.projects, ...data.guardians].find(g => groupId(g) === groupKey);
  if (!group && selection !== "all") {
    closePanel();
    selection = "all";
    focus = selection;
    $("#notice").textContent = "That selection is no longer available. Showing All work.";
  }
  remember();
  nav.replaceChildren();
  element("h1", nav, "Legion");
  navigation(null);
  element("h2", nav, "Projects");
  for (const project of data.projects) {
    navigation(project);
    const id = groupId(project);
    if (id !== groupKey || data.project?.id !== project.id || !projectView) continue;
    for (const [name, box] of [["goals", projectView.goals_box], ["backlog", projectView.backlog]]) {
      const target = id + "/" + name;
      const node = button(nav, target, name === "goals" ? "Goals" : "Backlog", () => choose(target), "split child-page");
      if (target === selection) node.setAttribute("aria-current", "page");
      if (box.badge.text) element("small", node, box.badge.text, "muted");
    }
  }
  element("h2", nav, "Guardians");
  data.guardians.forEach(navigation);
  view.replaceChildren();
  for (const issue of data.problems) {
    const target = projectById(issue.id)?.name || (issue.id && guardian(issue.id));
    element("div", view, [target, issue.message, issue.fix].filter(Boolean).join(" · "), "low");
  }
  if (group?.path && page) pageView(group, page);
  else if (group) focusView(group);
  else allWork();
  // A story can give way to its window, and a milestone to its goal in Also in work.
  const kept = id => {
    if (!id || find(id)) return id;
    const goal = id.startsWith("goal:") && id.split(":milestone:")[0];
    if (goal && find(goal) && !projectView?.top.some(box => box.id === goal)) {
      const display = projectView?.goals.find(item => item.row.id === goal);
      if (display?.steps.some(step => goal + ":" + step.id === id && step.value.text !== "dropped")) return goal;
    }
    return id.replace(/^now\/story:/, "now/");
  };
  opened = kept(opened);
  focus = kept(focus);
  if (opened) {
    const node = find(opened);
    if (node) showWorkPanel(node);
    else {
      closePanel();
      $("#notice").textContent = "That item is no longer available.";
      focus = selection;
    }
  }
  if (focus) (find(focus) || find(selection)).focus({preventScroll:true});
  main.scrollTop = top;
  nav.scrollTop = offset;
}

document.addEventListener("keydown", event => {
  if (event.altKey || event.ctrlKey || event.metaKey || !data) return;
  const key = event.key;
  if (panel.open) {
    if (key === "ArrowDown" || key === "ArrowUp") {
      event.preventDefault();
      panel.scrollBy(0, key === "ArrowDown" ? 65 : -65);
    }
    return;
  }
  if (key === "Escape" && selection !== "all") {
    choose(selection.includes("/") ? selection.split("/")[0] : "all");
    find(selection).focus();
  }
  if (!key.startsWith("Arrow")) return;
  event.preventDefault();
  const current = document.activeElement;
  const buttons = [...document.querySelectorAll("nav button, main button")];
  const index = buttons.indexOf(current);
  const column = current.closest(".grid > div");
  const row = current.closest(".counts, .goal-summary");
  let next;
  if (index < 0) next = find(selection);
  else if (key === "ArrowRight") next = nav.contains(current) ? main.querySelector("button") : column?.nextElementSibling?.querySelector("button") || buttons[index+1];
  else if (key === "ArrowLeft") next = column?.previousElementSibling?.querySelector("button") || (row?.contains(buttons[index-1]) && buttons[index-1]) || find(selection);
  else next = buttons[index + (key === "ArrowDown" ? 1 : -1)];
  next?.focus();
});

function request(path, bearer) {
  return fetch(path, {headers:{Authorization:"Bearer " + bearer}, mode:"same-origin", credentials:"omit", redirect:"error", signal:AbortSignal.timeout(15000)});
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
  if (panelPath.length && data.project) return data.project.id + "/goals/" + panelPath.at(-1);
  return openedProject || (selection?.startsWith("project:") ? selection.slice(8) : "");
}

function navigate() {
  changed = true;
  read();
}

// An open panel covers the page, so it carries the same words.
function setStatus(text) {
  for (const status of [$("#status"), $("#panel-status")]) if (status.textContent !== text) status.textContent = text;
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
      if (selection.startsWith("project:")) selection = "all";
      remember();
      $("#notice").textContent = "This page is no longer available.";
      if (data) draw();
      changed = true;
      return;
    }
    if (!reply.ok) throw new Error();
    const answer = await reply.json();
    if (!current()) return;
    setStatus("");
    const snapshot = JSON.stringify({...answer.data, read_at:answer.data.read_at.slice(0, 16), display:answer.display});
    if (previous === snapshot) return;
    data = answer.data;
    ({known, work:display, project:projectView, roles, guardian_repairs:guardianRepairs, quiet:quietIds} = answer.display);
    work = (data.runs || []).map(run => ({...run, uid:"run:" + run.id, projects:run.project ? [run.project] : []}));
    for (const g of data.guardians) {
      for (const chat of g.conversations) work.push({...chat, uid:"chat:" + chat.session + ":" + chat.id, guardian:g.id});
    }
    draw();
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
