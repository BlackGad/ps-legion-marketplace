"use strict";
const $ = selector => document.querySelector(selector);
const nav = $("nav"), main = $("main"), view = $("#view"), panel = $("dialog"), details = $("#details");
const reopen = "Run legion dashboard again.";
const stale = "The dashboard is not up to date.";
let key, timer, reading = false, changed = false, attempt = 0;
let by, selection, opened, data, work, known, display, previous;
const limitsInterval = "{limitsInterval}";
const resetCountdown = "{resetCountdown}";
const resetUnits = ["{resetUnits}"];
let quota, quotaTimer, quotaDue = 0, quotaReading = false, quotaFailed = false;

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
  if (value) element("span", line, value, pill ? "pill " + color : color);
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

function inProject(item, p) {
  return p ? item.projects.includes(p.path) : !item.projects.length;
}

function lettersFor(group) {
  if (!data.letters) return null;
  if (!group) return data.letters;
  return data.letters.filter(letter => group.path ? letter.project === group.id : letter.guardian === group.id);
}

function workFor(group) {
  if (!group) return work;
  return work.filter(item => group.path ? inProject(item, group) : item.guardian === group.id);
}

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
  const id = groupId(group), items = workFor(group), n = items.length, letters = lettersFor(group);
  const node = button(nav, id, group?.name || "All work", () => choose(id), "split");
  if (id === selection) node.setAttribute("aria-current", "page");
  const amount = known || n ? String(n) : "Not known";
  if (letters?.length) element("small", node, amount + " · " + count(letters.length, "letter"), "owner");
  else if (!letters) element("small", node, amount + " · Inbox unknown", "low");
  else if (n || !known) element("small", node, amount, underWork(group, items) ? "running" : "muted");
  else node.classList.add("quiet");
}

// A panel follows its opener across readings, including when rows change order.
function opener(parent, id, text, render, style, projectId) {
  const node = button(parent, id, text, () => {
    opened = id;
    showPanel(node);
    if (projectId && data.project?.id !== projectId) navigate();
  }, style);
  node.render = render;
  node.projectId = projectId;
  return node;
}

function showPanel(node) {
  const scroll = panel.open ? panel.scrollTop : 0;
  const focusedGoal = document.activeElement.closest("details")?.dataset.goal;
  const expanded = [...details.querySelectorAll("details[open]")].map(item => item.dataset.goal);
  details.replaceChildren();
  node.render();
  for (const fold of details.querySelectorAll("details")) {
    fold.open = expanded.includes(fold.dataset.goal);
    if (focusedGoal === fold.dataset.goal) fold.querySelector("summary").focus({preventScroll:true});
  }
  if (panel.open && !panel.contains(document.activeElement)) $("#close").focus({preventScroll:true});
  if (!panel.open) panel.showModal();
  panel.scrollTop = scroll;
}

function closePanel() {
  if (panel.open) panel.close();
  find(opened)?.focus({preventScroll:true});
  opened = null;
  details.replaceChildren();
}

$("#close").onclick = closePanel;
panel.oncancel = event => { event.preventDefault(); closePanel(); };
panel.onclose = () => { if (!panel.open && opened) closePanel(); };
if (!("closedBy" in panel)) {
  let startedOutside = false;
  const outside = event => {
    const {left, top, right, bottom} = panel.getBoundingClientRect();
    return event.clientX < left || event.clientX >= right || event.clientY < top || event.clientY >= bottom;
  };
  panel.onpointerdown = event => { startedOutside = event.button === 0 && outside(event); };
  panel.onpointercancel = () => { startedOutside = false; };
  panel.onclick = event => {
    if (startedOutside && event.detail && outside(event)) closePanel();
    startedOutside = false;
  };
}

function title(label, text) {
  element("h2", details, label);
  element("h3", details, text).id = "title";
}

function widget(parent, id, text, render) {
  const card = element("section", parent);
  const header = element("h2", card);
  const open = opener(header, id, text, render);
  card.onclick = event => { if (!event.target.closest("button")) open.click(); };
  return card;
}

function workCard(parent, item, hideGuardian = false, overview = false) {
  const {label, color, endLabel, endColor} = display[item.uid];
  split(parent, item.title || (item.session ? "Untitled conversation" : item.id), overview && endLabel ? endLabel : label, overview && endColor ? endColor : color, true);
  if (item.intent) element("span", parent, item.intent, "reason");
  const meta = element("span", parent, null, "meta");
  if (!hideGuardian) element("i", meta, guardian(item.guardian) + " · ", "guardian");
  meta.append(item.account);
}

function workRows(card, items, prefix, hideGuardian = false, overview = false) {
  for (const item of items) {
    const row = opener(card, prefix + "/" + item.uid, null, () => workPanel(item), "work", item.task_key ? project(item.project)?.id : null);
    workCard(row, item, hideGuardian, overview);
  }
  if (!items.length) element("div", card, known ? "No work" : "Not known", "muted");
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
  if (!item.task_key) return;
  const [id, number] = item.task_key.split("/");
  const projectId = project(item.project)?.id;
  const roadmap = data.project?.id === projectId ? data.project?.roadmap : null;
  const milestone = roadmap?.goals.flatMap(g => g.milestones || []).find(m => m.id === id);
  if (milestone) {
    const position = (milestone.tasks || []).findIndex(task => task.id === number);
    const task = position < 0 ? "Task " + number + " not found" : "task " + (position + 1) + " of " + milestone.tasks.length;
    element("div", details, milestone.title + " · " + task, "label");
    description(details, milestone.description);
    for (const task of milestone.tasks || []) taskRow(details, task, number);
  } else {
    const status = !projectId || (roadmap && !roadmap.problems.length) ? "Not known" : roadmapStatus(projectId);
    element("div", details, "Task " + number + " · " + status, "label");
  }
  const others = work.filter(other => other !== item && other.project === item.project && other.task_key === item.task_key);
  if (others.length) element("div", details, "Other runs for this task", "label");
  for (const other of others) workCard(element("div", details, null, "tile"), other);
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

function inboxWidget(parent, group) {
  const letters = lettersFor(group);
  const render = () => inboxPanel(group.name, letters);
  const card = widget(parent, "inbox", group.path ? "Inbox" : "Needs you", render);
  for (const letter of letters || []) {
    const where = projectById(letter.project);
    const label = group.path && letter.guardian ? "Letter to " + guardian(letter.guardian) : where ? "Letter in " + where.name : "Letter";
    split(opener(card, "letter:" + letter.id, null, render, "row"), label, "needs you", "owner");
  }
  if (!letters?.length) element("div", card, letters ? "No letters need you" : "Not known", "muted");
}

function current(items) {
  return items.find(item => item.status === "active") || items.find(item => item.status === "waiting");
}

function description(parent, text) {
  if (text) element("div", parent, text, "description muted");
}

function taskRow(parent, task, selected, open) {
  const row = open ? opener(parent, "task:" + task.id, null, open, "row") : element("div", parent, null, "row");
  const style = {active:"running", done:"done", waiting:"owner"}[task.status] || "muted";
  const line = split(row, task.id + " " + task.title, task.status, style);
  if (selected === task.id) line.firstChild.className = "selected";
  if (!open || ["active", "waiting"].includes(task.status)) description(row, task.description);
}

function goalPanel(goal, goals, steps, done, label) {
  title("Goal · " + label, goal.title);
  description(details, goal.description);
  const uncertain = data.project.history_problems.length;
  if (!uncertain) progress(details, done, steps.length);
  if (uncertain || data.project.done_milestones.length) element("div", details, "Earlier milestones are found by the goal’s title.", "meta");
  for (const problem of data.project.history_problems) element("div", details, problem, "low");
  const line = element("ol", details);
  for (const step of steps) {
    const row = timeline(line, step.name, step.state, step.stage, step.color);
    description(row, step.milestone?.description);
    if (step.stage === "current") {
      for (const task of step.milestone.tasks || []) taskRow(row, task);
    }
  }
  for (const other of goals) {
    if (goal === other) continue;
    const fold = element("details", details);
    fold.dataset.goal = other.id;
    element("summary", fold, other.title + " · " + other.status);
    description(fold, other.description);
    for (const m of other.milestones || []) {
      split(fold, m.title, m.status, "muted");
      description(fold, m.description);
      for (const task of m.tasks || []) taskRow(fold, task);
    }
  }
}

function milestonePanel(goal, milestone) {
  title("Milestone", milestone.title);
  description(details, milestone.description);
  const tasks = milestone.tasks || [], done = tasks.filter(t => t.status === "done").length;
  split(element("div", details, null, "label"), "Goal · " + goal.title, tasks.length ? done + " of " + tasks.length : "", "running");
  progress(details, done, tasks.length);
  for (const task of tasks) taskRow(details, task);
}

function goalWidget(projectDetails) {
  const {roadmap, done_milestones: earlier, history_problems: problems} = projectDetails;
  const goals = roadmap.goals.filter(g => !["done", "dropped"].includes(g.status));
  const goal = current(goals) || goals[0];
  const empty = roadmap.problems.length ? "Roadmap not available" : "None planned";
  if (!goal) {
    element("div", element("section", view), "Goal · " + empty, "muted");
    return {};
  }
  const milestones = goal.milestones || [], now = current(milestones);
  const tasks = now?.tasks || [], doneTasks = tasks.filter(t => t.status === "done").length;
  const past = milestones.filter(m => m.status === "done");
  const later = milestones.filter(m => m !== now && !["done", "dropped"].includes(m.status));
  const steps = [
    ...earlier.map(name => ({name, state:"done", stage:"past", color:"done"})),
    ...past.map(m => ({name:m.title, milestone:m, state:"done", stage:"past", color:"done"})),
    ...(now ? [{name:now.title, milestone:now, state:"now" + (tasks.length ? " · " + doneTasks + " of " + tasks.length + " tasks" : ""), stage:"current", color:now.status === "waiting" ? "owner" : "running"}] : []),
    ...later.map((m, i) => ({name:m.title, milestone:m, state:m.status === "planned" ? i ? "later" : "next" : m.status, stage:"", color:"muted"})),
  ];
  const done = earlier.length + past.length;
  const label = problems.length ? "Earlier milestones · Not known" : done + " of " + steps.length + " milestones done";
  const card = widget(view, "goal:" + goal.id, "Goal", () => goalPanel(goal, goals, steps, done, label));
  card.className = "goal-summary";
  element("span", card.querySelector("h2"), label, "muted");
  element("h3", card, goal.title);
  description(card, goal.description);
  const line = element("ol", card, null, "milestone-line");
  for (const step of steps) {
    const slot = element("li", line, null, step.stage);
    if (!step.milestone) slot.onclick = event => event.stopPropagation();
    const node = step.milestone ? opener(slot, "milestone:" + step.milestone.id, null, () => milestonePanel(goal, step.milestone)) : slot;
    element("b", node, step.name).title = step.name;
    element("span", node, step.state, step.color);
  }
  return {goal, now, tasks, doneTasks};
}

function milestoneWidget(parent, {goal, now, tasks, doneTasks}, empty) {
  if (!now) {
    element("div", element("section", parent), "Current milestone · " + empty, "muted");
    return;
  }
  const render = () => milestonePanel(goal, now);
  const card = widget(parent, "milestone", "Current milestone", render);
  card.className = "milestone-summary";
  if (tasks.length) element("span", card.querySelector("h2"), doneTasks + " of " + tasks.length, "running");
  element("h3", card, now.title);
  description(card, now.description);
  progress(card, doneTasks, tasks.length);
  if (doneTasks) split(opener(card, "done-tasks", null, render, "row"), count(doneTasks, "task"), "done", "done");
  const active = tasks.filter(t => ["active", "waiting"].includes(t.status));
  const planned = tasks.filter(t => t.status === "planned");
  for (const task of [...active, ...planned.slice(0, 3)]) taskRow(card, task, null, render);
  if (planned.length > 3) opener(card, "more-tasks", (planned.length - 3) + " more", render, "row muted");
}

function backlogWidget(parent, p, items) {
  const day = (item, options) => new Date(item.id.slice(0, 4), item.id.slice(4, 6) - 1, item.id.slice(6, 8)).toLocaleDateString("en-GB", options);
  const render = () => {
    title("Backlog of " + p.name, count(items.length, "item"));
    for (const item of items) {
      const card = element("div", details, null, "tile");
      split(card, item.title + (item.status === "planned" ? " · planned" : ""), day(item, {day:"numeric", month:"short", year:"numeric"}), "muted", true);
      element("div", card, item.reason, "reason");
    }
  };
  const card = widget(parent, "backlog", "Backlog", render);
  card.className = "backlog-summary";
  element("span", card.querySelector("h2"), items.length);
  for (const item of items.slice(0, 3)) {
    const row = opener(card, "backlog:" + item.id, null, render, "row");
    split(row, item.title, day(item, {day:"numeric", month:"short"}), "muted");
  }
  if (items.length > 3) opener(card, "more-backlog", (items.length - 3) + " more", render, "row muted");
  if (!items.length) element("div", card, "No open items", "muted");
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
  const items = workFor(group), letters = lettersFor(group);
  const head = element("header", view);
  const name = element("div", head);
  element("b", name, group.name, group.path ? "project" : "guardian");
  if (letters?.length) element("span", name, letterCount(letters.length), "pill owner");
  if (group.path) {
    const projectDetails = data.project?.id === group.id ? data.project : null;
    const roadmap = projectDetails && goalWidget(projectDetails);
    const {left, right} = columns();
    workRows(widget(left, "now", "Now", () => workList("Now", items)), items, "now");
    inboxWidget(left, group);
    if (!projectDetails) return void element("div", right, roadmapStatus(group.id), "muted");
    backlogWidget(left, group, projectDetails.backlog_items);
    milestoneWidget(right, roadmap, projectDetails.roadmap.problems.length ? "Not known" : "None");
  } else {
    const {left, right} = columns();
    const projects = [...data.projects, null].filter(p => items.some(item => inProject(item, p)));
    const closing = items.filter(toClose).length;
    element("div", head, known || items.length ? (items.length - closing) + " running or open · " + closing + " to close · " + count(projects.filter(Boolean).length, "project") : "Not known", "muted");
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
  const letters = data.letters;
  const inbox = opener(counts, "needs", null, () => inboxPanel("", letters), letters?.length ? "attention" : "");
  element("b", inbox, letters?.length ?? "Not known");
  inbox.append("needs you");
  function counter(label, items) {
    const node = opener(counts, label, null, () => workList(label, items));
    element("b", node, known || items.length ? items.length : "Not known");
    node.append(label);
  }
  counter("running", work.filter(active));
  counter("to close", work.filter(toClose));
  counter("open chats", work.filter(item => item.session));
  drawLimits(counts);
  const {left, right} = columns(true);
  const quiet = [];
  let index = 0;
  for (const group of by === "project" ? data.projects : data.guardians) {
    const items = workFor(group), mail = lettersFor(group);
    if (!items.length && !mail?.length) {
      quiet.push(group.name);
      continue;
    }
    const id = groupId(group);
    const card = element("section", index++ % 2 ? right : left);
    card.onclick = event => { if (!event.target.closest("button")) choose(id); };
    const open = button(card, "card:" + id, null, () => choose(id));
    const line = split(open, group.name, mail?.length ? count(mail.length, "letter") : "", "owner", true);
    line.firstChild.className = "group " + (group.path ? "project" : "guardian");
    if (group.path) {
      element("span", open, heading(group), "muted");
      if (group.under_work) element("span", open, "Under work", "running");
    }
    workRows(card, items, id, false, true);
  }
  const none = work.filter(item => !item.projects.length);
  const loose = (letters || []).filter(letter => !projectById(letter.project));
  if ((none.length || loose.length) && by === "project") {
    const card = widget(right, "none", "No project", () => {
      if (none.length) workList("No project", none);
      if (loose.length) inboxPanel("No project", loose);
    });
    if (none.length) workRows(card, none, "none", false, true);
    for (const letter of loose) split(opener(card, "loose:" + letter.id, null, () => inboxPanel("No project", [letter]), "row"), "Letter", "needs you", "owner");
  }
  if (quiet.length) element("section", right, (known ? "Quiet · " : "Not known · ") + quiet.join(", "), "muted");
  if (!data.projects.length && by === "project") element("div", left, "No projects yet. A project appears when a Guardian has read its whole context or works on it.", "muted");
  if (!work.length && known) element("div", left, "Nothing is running.", "muted");
}

function draw() {
  let focus = document.activeElement.dataset.id;
  const top = main.scrollTop, offset = nav.scrollTop;
  const group = [...data.projects, ...data.guardians].find(g => groupId(g) === selection);
  if (!group && selection !== "all") {
    closePanel();
    selection = "all";
    focus = selection;
    $("#notice").textContent = "That selection is no longer available. Showing All work.";
  }
  nav.replaceChildren();
  element("h1", nav, "Legion");
  navigation(null);
  element("h2", nav, "Projects");
  data.projects.forEach(navigation);
  element("h2", nav, "Guardians");
  data.guardians.forEach(navigation);
  view.replaceChildren();
  for (const issue of data.problems) {
    const target = projectById(issue.id)?.name || (issue.id && guardian(issue.id));
    element("div", view, [target, issue.message, issue.fix].filter(Boolean).join(" · "), "low");
  }
  if (group) focusView(group);
  else allWork();
  if (opened) {
    const node = find(opened);
    if (node) showPanel(node);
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
    choose("all");
    find("all").focus();
  }
  if (!key.startsWith("Arrow")) return;
  event.preventDefault();
  const current = document.activeElement;
  const buttons = [...document.querySelectorAll("nav button, main button")];
  const index = buttons.indexOf(current);
  const column = current.closest(".grid > div");
  let next;
  if (index < 0) next = find(selection);
  else if (key === "ArrowRight") next = nav.contains(current) ? main.querySelector("button") : column?.nextElementSibling?.querySelector("button") || buttons[index+1];
  else if (key === "ArrowLeft") next = column?.previousElementSibling?.querySelector("button") || (current.closest(".counts, .goal-summary") && buttons[index-1]) || find(selection);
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

function navigate() {
  changed = true;
  read();
}

function setStatus(text) {
  const status = $("#status");
  if (status.textContent !== text) status.textContent = text;
}

async function read() {
  clearTimeout(timer);
  if (!key || document.hidden || reading) return;
  reading = true;
  changed = false;
  const opening = attempt, started = performance.now();
  const id = selection.startsWith("project:") ? selection.slice(8) : find(opened)?.projectId;
  let serviceMs = Infinity, retry;
  try {
    const reply = await request("/dashboard/view" + (id ? "?" + new URLSearchParams({project:id}) : ""), key);
    if (opening !== attempt || changed) return;
    serviceMs = Number(reply.headers.get("Dashboard-Read-Ms") ?? Infinity);
    if (reply.status === 202) {
      retry = 300;
      return;
    }
    if (reply.status === 403) {
      key = null;
      setStatus(reopen);
      return;
    }
    if (reply.status === 404) {
      closePanel();
      if (selection.startsWith("project:")) selection = "all";
      $("#notice").textContent = "This project is no longer available.";
      if (data) draw();
      changed = true;
      return;
    }
    if (!reply.ok) throw new Error();
    const answer = await reply.json();
    if (opening !== attempt || changed) return;
    setStatus("");
    const snapshot = JSON.stringify({...answer.data, read_at:answer.data.read_at.slice(0, 16), display:answer.display});
    if (previous === snapshot) return;
    data = answer.data;
    known = answer.display.known;
    display = answer.display.work;
    work = (data.runs || []).map(run => ({...run, uid:"run:" + run.id, projects:run.project ? [run.project] : []}));
    for (const g of data.guardians) {
      for (const chat of g.conversations) work.push({...chat, uid:"chat:" + chat.session + ":" + chat.id, guardian:g.id});
    }
    draw();
    previous = snapshot;
  } catch {
    if (opening === attempt) setStatus("Read failed. " + stale + " " + reopen);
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
  if (!code) return;
  try {
    const reply = await request("/dashboard/key", code);
    if (!reply.ok) return;
    const grant = await reply.json();
    if (current !== attempt) return;
    key = grant.key;
  } catch {
    return;
  }
  previous = null;
  by = opening.get("by") === "guardian" ? "guardian" : "project";
  selection = opening.has("project") ? "project:" + opening.get("project") : "all";
  setStatus("Loading…");
  navigate();
  readLimits();
}

document.addEventListener("visibilitychange", read);
document.addEventListener("visibilitychange", readLimits);
window.addEventListener("hashchange", openView);
openView();
