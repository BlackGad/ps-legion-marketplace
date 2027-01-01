// Page nodes, shared state and lookup.
"use strict";
const $ = selector => document.querySelector(selector);
const nav = $("nav"), main = $("main"), view = $("#view"), panel = $("dialog"), details = $("#details");
const reopen = "Run legion dashboard again.";
// Under another address than this computer's own, a pasted token takes the place of the view key.
const outside = "{outside}" === "true";
const wrongToken = "This token does not work. Check it or make a new one in Legion.";
const unreadableTokens = "Cannot read or save tokens. Check service folder permissions.";
const signin = $("#signin"), tokenField = $("#token"), signError = $("#sign-error"), signed = $("#signed");
const signedName = $("#signed-name");
const stale = "The dashboard is not up to date.";
const restarted = "Legion was probably restarted. Open Dashboard in Legion or run legion dashboard.";
const silent = outside ? "Legion tries again by itself. If this stays, reload the page." : "If Legion was restarted, open Dashboard in Legion or run legion dashboard.";
// The browser gives each tab its own store, so a reload finds the view key and the choice again.
const tabKey = "legion-dashboard-tab";
let key, timer, reading = false, changed = false, attempt = 0;
let by, selection, data, work, known, display, projectView, historyPage, artifacts, documentsPage, activeFile, roles, guardianRepairs, quietIds, sentAnswers, overview, workById, previous;
const addresses = [];
let packEmpty, packRows = [];
let pinFocus;
let listFilter = "all", previewScroll = 0;
let scrollBeforeLarge;
let rangeDates = [];
let returningTo;
const limitsInterval = "{limitsInterval}";
const resetCountdown = "{resetCountdown}";
const resetUnits = ["{resetUnits}"];
let quota, quotaTimer, quotaDue = 0, quotaReading = false, quotaFailed = false;

function remember() {
  const list = selection?.includes("/");
  const row = list ? addresses[0] : undefined;
  const place = row && (addresses.at(-1).id.match(/^(?:pack|file):([\s\S]+)$/)?.[1] || row.place);
  const filters = list ? {listFilter, rangeDates} : {};
  if (key) try { sessionStorage.setItem(tabKey, JSON.stringify({key, by, selection, place, row:row?.id, ...filters})); } catch {}
}

function recall() {
  try { return JSON.parse(sessionStorage.getItem(tabKey)); } catch { return null; }
}

function forget() {
  try { sessionStorage.removeItem(tabKey); } catch {}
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

const projectById = id => data.projects.find(p => p.id === id);

function roadmapStatus(id) {
  return data.problems.some(p => p.about === "project" && p.id === id) ? "Roadmap not available" : "Loading…";
}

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

function waiting(group) {
  return itemsOf(data.needs, group).filter(need => !need.older).length;
}

const needsText = n => n + (n === 1 ? " needs you" : " need you");

function groupId(group) {
  return group ? (group.path ? "project:" : "guardian:") + group.id : "all";
}

function currentOwner(id = selection.split("/")[0]) {
  return [...data.projects, ...data.guardians].find(group => groupId(group) === id);
}

function taskKey(task) {
  return "task:" + task.goalId + "/" + task.milestoneId + "/" + task.id;
}

function milestoneKey(item) {
  return "milestone:" + item.goalId + "/" + item.id;
}

function readPlace() {
  return addresses.findLast(item => item.place)?.place || inlinePlace || (selection && selection !== "all" ? selection.replace(/^project:/, "") : "");
}
