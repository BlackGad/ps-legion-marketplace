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

// Every change of the sign-in empties the field. While a token is checked, nobody can give another one.
function emptyForm(checking = false) {
  tokenField.value = "";
  tokenField.disabled = $("#sign-in").disabled = checking;
}

function showSignIn(error = "") {
  emptyForm();
  signed.hidden = true;
  signedName.textContent = "";
  $("#sign-warning").hidden = location.protocol === "https:";
  signError.textContent = error;
  signin.hidden = false;
  // A disabled field loses the keyboard, so give it back.
  tokenField.focus();
}

function signIn() {
  // An empty field tries the token that the tab kept while Legion could not read its tokens.
  const token = tokenField.value.trim() || recall()?.key;
  if (!token) return showSignIn("Paste a token first.");
  // A header cannot carry every character, and no token has other ones.
  if (!/^[!-~]+$/.test(token)) return showSignIn(wrongToken);
  showSignIn();
  emptyForm(true);
  attempt++;
  [key, by, selection, previous] = [token, "project", "all", null];
  remember();
  setStatus("Loading…");
  navigate();
  readLimits();
}

// Clears all the page shows and holds. A new attempt drops the replies still on their way.
function endSignIn(error, keepToken = false) {
  if (!keepToken) forget();
  key = null;
  menuOpen = false;
  returningTo = undefined;
  inlineItems.clear();
  inlinePlace = null;
  clearInlineSpace();
  diagrams.clear();
  attempt++;
  clearTimeout(timer);
  clearTimeout(quotaTimer);
  closePanel(false, false);
  data = display = projectView = historyPage = artifacts = documentsPage = roles = guardianRepairs = quietIds = sentAnswers = overview = previous = quota = undefined;
  work = [];
  workById = new Map();
  for (const child of [...view.children]) if (child !== packSearch && child !== rangeEditor) view.removeChild(child);
  nav.replaceChildren();
  [selection, listFilter, rangeDates, packRows, packEmpty, pinFocus] = ["all", "all", [], [], null, null];
  packSearch.value = "";
  packSearch.hidden = rangeEditor.hidden = true;
  [openQuota, quotaDue, quotaFailed] = [null, 0, false];
  answerNotice = canAnswer = undefined;
  sendingAnswers.clear();
  changedAnswers.clear();
  replacedAnswers.clear();
  setStatus("");
  setNotice("");
  showSignIn(error);
}

$("#signin form").onsubmit = event => { event.preventDefault(); signIn(); };
$("#sign-out").onclick = () => endSignIn("");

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
    if (tag === "pre" && extra === "mermaid") drawDiagram(node);
  }
}

const diagrams = new Map();
const diagramSources = () => [...document.querySelectorAll(".diagram > pre")];
let diagramFrame, diagramQueue = Promise.resolve(), diagramCount = 0;

async function renderDiagram(id, source, bearer) {
  let deadline;
  const {promise, resolve} = Promise.withResolvers();
  const receive = event => {
    if (event.source !== diagramFrame.contentWindow || event.origin !== "null") return;
    if (event.data?.id !== id) return;
    const {svg, width} = event.data;
    if (typeof svg === "string" && svg.length < 1024 * 1024 && Number.isSafeInteger(width) && width > 0) resolve({svg, width});
    else resolve(null);
  };
  try {
    if (key !== bearer) return;
    if (!diagramFrame) {
      const reply = await request("/dashboard/diagram", bearer, {method:"POST", referrerPolicy:"same-origin"});
      const {box} = await reply.json();
      if (!reply.ok || !/^dt-[0-9a-f]{64}$/.test(box) || key !== bearer) return;
      const frame = document.createElement("iframe");
      frame.className = "diagram-bench";
      frame.setAttribute("sandbox", "allow-scripts");
      frame.src = "/dashboard/box?" + new URLSearchParams({page:box});
      await new Promise(loaded => {
        frame.onload = loaded;
        document.body.append(frame);
      });
      diagramFrame = frame;
    }
    window.addEventListener("message", receive);
    deadline = setTimeout(() => {
      diagramFrame.remove();
      diagramFrame = null;
      resolve(null);
    }, 5000);
    diagramFrame.contentWindow.postMessage({id, source}, "*");
    return await promise;
  } catch {
    return undefined;
  } finally {
    clearTimeout(deadline);
    window.removeEventListener("message", receive);
  }
}

async function drawDiagram(source) {
  const id = ++diagramCount, text = source.textContent;
  const occurrence = diagramSources().filter(pre => pre.textContent === text).length;
  const box = document.createElement("div");
  box.className = "diagram";
  source.replaceWith(box);
  const waiting = element("p", box, "Loading…", "muted");
  source.hidden = true;
  box.append(source);
  queueMicrotask(() => {
    if (id !== diagramCount) return;
    const visible = new Set(diagramSources().map(pre => pre.textContent));
    for (const saved of diagrams.keys()) if (!visible.has(saved)) diagrams.delete(saved);
  });
  let saved = diagrams.get(text);
  if (!saved) {
    const bearer = key;
    saved = {id, showSource:false};
    diagrams.set(text, saved);
    saved.pending = diagramQueue = diagramQueue.then(async () => {
      if (diagrams.get(text) !== saved) return;
      if (diagramSources().some(pre => pre.textContent === text)) saved.result = await renderDiagram(id, text, bearer);
      if (saved.result === undefined && diagrams.get(text) === saved) diagrams.delete(text);
      return saved.result;
    });
  }
  try {
    const cached = saved.result;
    const result = cached === undefined ? await saved.pending : cached;
    if (result === undefined) {
      box.retryDiagram = () => { box.replaceWith(source); drawDiagram(source); };
      return;
    }
    const {svg, width} = result;
    box.style.setProperty("--diagram-width", width + "px");
    const picture = document.createElement("div"), image = element("img", picture);
    picture.className = "diagram-picture";
    image.alt = "Diagram";
    image.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svg);
    if (!cached) await image.decode();
    const toggle = button(box, `diagram-source:${saved.id}:${occurrence}`, "Source", () => {
      saved.showSource = source.hidden;
      show();
    }, "diagram-switch");
    const show = () => {
      picture.hidden = saved.showSource;
      source.hidden = !picture.hidden;
      toggle.textContent = source.hidden ? "Source" : "Diagram";
    };
    show();
    waiting.remove();
    box.prepend(toggle, picture);
  } catch {
    saved.result = null;
    source.hidden = false;
    waiting.textContent = "This diagram could not be drawn.";
    box.append(waiting);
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
  if (!id) return;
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

function date(time, showToday = false) {
  if (!time) return "Not known";
  const when = new Date(time);
  const today = when.toDateString() === new Date(data.read_at).toDateString();
  const day = today ? (showToday ? "today " : "") : when.toLocaleDateString("en-GB", {day:"numeric", month:"short"}) + " ";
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

const narrow = () => document.body.clientWidth <= 700;
const inlineItems = new Map();
let inlinePlace, inlineScroll;

function clearInlineSpace() {
  view.style.removeProperty("--inline-before");
  view.style.removeProperty("--inline-after");
  inlineScroll = undefined;
}

main.onscroll = () => {
  if (inlineScroll === undefined || main.scrollTop === inlineScroll) return;
  const top = main.scrollTop - (parseFloat(view.style.getPropertyValue("--inline-before")) || 0);
  clearInlineSpace();
  main.scrollTop = top;
};

function keepInlineTitle(node, top) {
  main.scrollTop += node.getBoundingClientRect().top - top;
  const gap = top - node.getBoundingClientRect().top;
  // At either scroll limit, make the room needed to keep the pressed title under the finger.
  if (Math.abs(gap) >= 1) {
    const side = gap > 0 ? "--inline-before" : "--inline-after";
    const current = parseFloat(view.style.getPropertyValue(side)) || 0;
    view.style.setProperty(side, (current + Math.abs(gap)) + "px");
    if (gap < 0) main.scrollTop -= gap;
    inlineScroll = main.scrollTop;
  } else if (inlineScroll !== undefined) inlineScroll = main.scrollTop;
}

function inPlace(node, list, render) {
  const key = selection + "|" + list;
  const id = node.dataset.id;
  const open = inlineItems.get(key) === id;
  node.setAttribute("aria-expanded", String(open));
  node.onclick = () => {
    const top = node.getBoundingClientRect().top, before = readPlace();
    if (open) inlineItems.delete(key);
    else inlineItems.set(key, id);
    clearInlineSpace();
    draw();
    const kept = find(id);
    if (kept) {
      keepInlineTitle(kept, top);
      kept.focus({preventScroll:true});
    }
    if (before !== readPlace()) navigate();
  };
  render(open);
}

const foldsKey = "legion-dashboard-folds";
const countNouns = {"needs-you":"request", windows:"window", inbox:"letter", milestone:"milestone", goals:"goal", backlog:"backlog item", artifacts:"artifact", history:"closed item"};
const spokenCount = (value, noun) => /^\d+$/.test(value) ? count(Number(value), noun || "item") : value === "?" ? "Count not known" : value;
let folds = {};
try { folds = JSON.parse(localStorage.getItem(foldsKey)) || {}; } catch {}

// On a phone a section folds under a line with its name and its number. Wider windows get the parent back.
function folding(parent, id, name, value, role, first = false) {
  if (!folded) return parent;
  const key = selection + "|" + id;
  const box = element("details", parent, null, id === "needs-you" ? "fold need" : "fold");
  box.open = folds[key] ?? (["needs-you", "windows", "milestone", "goals"].includes(id) || first && !firstShown);
  if (id !== "now" || known) folds[key] ??= box.open;
  firstShown ||= first;
  const summary = element("summary", box);
  summary.dataset.id = "fold:" + id;
  const noun = id === "accounts" ? "account" : countNouns[id.split(":")[0]];
  pageName(summary, name, value == null ? [] : [[value, role, spokenCount(value, noun)]]);
  let opened = box.open;
  box.ontoggle = () => {
    if (!box.isConnected || box.open === opened) return;
    folds[key] = opened = box.open;
    try { localStorage.setItem(foldsKey, JSON.stringify(folds)); } catch {}
  };
  return box;
}

function choose(id, detail = null) {
  menuOpen = false;
  returningTo = undefined;
  clearInlineSpace();
  if (folded && detail && (addresses.length || id !== selection)) {
    detail.from = {selection, listFilter, rangeDates, addresses:[...addresses], search:packSearch.value,
      main:main.scrollTop, detail:panel.open ? panel.scrollTop : view.querySelector(".list-preview")?.scrollTop,
      focus:document.activeElement.dataset.id};
  }
  if (addresses.length) closePanel(false);
  if (id !== selection) {
    packSearch.value = "";
    listFilter = id.endsWith("/history") ? "week" : "all";
    rangeDates = [];
  }
  selection = id;
  if (detail) addresses.push(detail);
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
  const expand = folded && group;
  const node = button(list, id, null, expand ? () => {
    menuOwner = menuOwner === id ? null : id;
    drawNavigation();
    restoreFocus(find(id));
  } : () => choose(id), "split");
  const counts = [];
  if (!known) counts.push(["?", "muted", "Work count not known"]);
  else if (n) counts.push([n, "running", count(n, "running item")]);
  if (amountWaiting) counts.push(["◆ " + amountWaiting, "owner", needsText(amountWaiting)]);
  pageName(node, name, counts);
  if (expand) {
    node.classList.add(group.path ? "project-owner" : "guardian-owner");
    node.setAttribute("aria-expanded", String(menuOpen && menuOwner === id));
    const [owner, page] = selection.split("/");
    if (owner === id) {
      node.setAttribute("data-current-owner", "");
      if (menuOwner !== id) element("small", node.childNodes[0], pageNames[page] || "Overview", "current-page");
    }
  } else if (id === selection) node.setAttribute("aria-current", "page");
  if (known && !n && !amountWaiting && !underWork(group, items)) node.classList.add("quiet");
}

function openDetail(address) {
  const before = readPlace(), nested = address.source.startsWith("detail:");
  setNotice("");
  if (!nested) addresses.length = 0;
  if (nested && folded && panel.open) addresses.at(-1).scroll = panel.scrollTop;
  addresses.push(address);
  if (nested) panel.scrollTop = 0;
  drawPanel();
  if (readPlace() !== before) navigate();
}

function opener(parent, source, text, id = source, style, place) {
  return button(parent, source, text, () => openDetail({id, place, source}), style);
}

function showPanel(render) {
  releaseFileCopy(activeFile);
  activeFile = null;
  const scroll = panel.open ? panel.scrollTop : 0;
  details.replaceChildren();
  render();
  placePhoneBar(true);
  if (panel.open && !panel.contains(document.activeElement)) (folded ? phoneControl : $("#close")).focus({preventScroll:true});
  if (!panel.open) panel.showModal();
  if (folded && !panel.contains(document.activeElement)) phoneControl.focus({preventScroll:true});
  panel.scrollTop = scroll;
}

let discardingDetailStep = false;

function syncDetailHistory() {
  const open = addresses.length > 0;
  if (discardingDetailStep || open === Boolean(history.state?.dashboardDetail)) return;
  if (open) history.pushState({dashboardDetail:true}, "");
  else {
    discardingDetailStep = true;
    history.back();
  }
}

function closePanel(refresh = true, returnFocus = true) {
  const before = readPlace();
  setLarge(false);
  if (panel.open) panel.close();
  placePhoneBar(false);
  const focus = find(addresses[0]?.source);
  releaseFileCopy(activeFile);
  activeFile = null;
  addresses.length = 0;
  previewScroll = 0;
  const pane = view.querySelector(".list-preview");
  if (pane) pane.parentElement.removeChild(pane);
  view.querySelector('.list-rows [aria-expanded="true"]')?.setAttribute("aria-expanded", "false");
  view.querySelector("[data-selected]")?.removeAttribute("data-selected");
  details.replaceChildren();
  filterPacks();
  drawPhoneBar();
  if (returnFocus) restoreFocus(focus);
  remember();
  // A page change can close one detail and open another in the same turn.
  queueMicrotask(syncDetailHistory);
  if (refresh && readPlace() !== before) navigate();
}

function backPanel() {
  const fromPage = folded && addresses.length === 1 && addresses[0].from;
  if (fromPage) {
    closePanel(false, false);
    ({selection, listFilter, rangeDates} = fromPage);
    packSearch.value = fromPage.search;
    addresses.push(...fromPage.addresses);
    previewScroll = fromPage.detail ?? 0;
    returningTo = fromPage;
    previous = null;
    remember();
    navigate();
    return;
  }
  if (addresses.length < 2 || (!folded && !panel.open)) return closePanel();
  const before = readPlace(), from = addresses.pop();
  if (folded && !panel.open) {
    drawPanel();
    const preview = view.querySelector(".list-preview");
    if (preview && addresses[0].scroll != null) preview.scrollTop = addresses[0].scroll;
    remember();
    find(from.source)?.focus({preventScroll:true});
    if (readPlace() !== before) navigate();
    return;
  }
  if (detailFor(addresses.at(-1)) === undefined) return closePanel();
  drawPanel();
  panel.scrollTop = folded ? addresses.at(-1).scroll ?? 0 : 0;
  find(from.source)?.focus({preventScroll:true});
  if (readPlace() !== before) navigate();
}

$("#close").onclick = closePanel;
panel.oncancel = event => {
  if (!folded) return;
  event.preventDefault();
  backPanel();
};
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
  if (narrow()) {
    const active = document.activeElement;
    const focusClose = scrollBeforeLarge && (active === document.body || active.dataset.id === "large-view");
    setLarge(false);
    if (focusClose) find("close-preview")?.focus({preventScroll:true});
  }
  if (data && narrow() !== folded) {
    const before = readPlace();
    clearInlineSpace();
    draw();
    if (before !== readPlace()) navigate();
  }
});
sizeNavigation();

function title(label, text) {
  addresses.at(-1).title = text;
  element("h2", details, label);
  element("h3", details, text).id = "title";
}

function widget(parent, id, text, detail, context) {
  const card = element("section", parent);
  const header = element("h2", card);
  const open = opener(header, id, text, detail, undefined, context);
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

function workCard(parent, item) {
  const {label, color, kindNote, kindColor, note, noteColor, age, runKind} = display[item.uid];
  const line = split(parent, itemTitle(item), label, color, true);
  if (runKind) line.firstChild.prepend(runSign(runKind));
  if (item.intent) element("span", parent, item.intent, "reason");
  if (note) element("div", parent, note, noteColor || "reason");
  const meta = element("span", parent, null, "meta");
  if (kindNote) {
    element("span", meta, kindNote, kindColor);
    meta.append(" · ");
  }
  element("i", meta, guardian(item.guardian), "guardian");
  if (item.account) meta.append((meta.childNodes.length ? " · " : "") + item.account);
  if (age) meta.append(" · " + age);
}

function accountDot(parent, color) {
  if (!color) return;
  const dot = element("i", parent);
  dot.style.backgroundColor = color;
  dot.setAttribute("aria-hidden", "true");
}

function storyParagraphs(parent, story) {
  const paragraphs = story.trim().split(/\r?\n(?:[ \t]*\r?\n)+/);
  const [first, ...lines] = paragraphs[0].split(/\r?\n/);
  const lead = element("p", parent, null, "story-paragraph");
  element("strong", lead, first);
  if (lines.length) lead.append("\n" + lines.join("\n"));
  for (const paragraph of paragraphs.slice(1)) element("p", parent, paragraph, "story-paragraph");
}

function windowStory(parent, item, prefix, full = false) {
  const {label, color, storyLine, accountColor, age} = display[item.uid];
  const box = element("div", parent, null, "window-story");
  const top = element("div", box, null, "top");
  const name = guardian(item.guardian);
  const title = itemTitle(item);
  const open = opener(top, prefix + item.uid, null, item.uid, "window-title");
  open.title = name + " · " + title;
  element("span", open, name, "guardian");
  open.append(" · " + title);
  if (!folded && item.account) {
    const account = element("span", top, "runs on ", "window-account");
    accountDot(account, accountColor);
    account.append(item.account);
  }
  const status = element("span", top, null, "window-status");
  if (item.working != null) element("span", status, label, "pill " + (color === "running" ? "wk" : "sb"));
  element("span", status, age);
  const related = full ? item.projects.map(project).filter(Boolean) : [];
  if (related.length) {
    const projects = element(folded ? "span" : "div", folded ? status : box, null, "window-projects");
    for (const p of related) button(projects, prefix + item.uid + ":" + p.id, p.name, () => choose(groupId(p)), "project");
  }
  if (folded) {
    const story = item.story?.trim() || "";
    const line = story.split(/\r?\n/, 1)[0] || storyLine;
    const first = line?.length > 140 ? line.slice(0, 139).trimEnd() + "…" : line;
    const more = story && story !== first;
    inPlace(open, prefix, expanded => {
      if (expanded && more) storyParagraphs(box, story);
      else if (first) element("p", box, first, "story-paragraph");
      if (more) element("span", box, expanded ? "Show less" : "Read more", "whole-story");
    });
    box.onclick = event => { if (!event.target.closest("a,button") && getSelection()?.isCollapsed) open.click(); };
  } else if (full && item.story) storyParagraphs(box, item.story);
  else if (storyLine || item.story) {
    const p = element("p", box, storyLine);
    if (item.story) opener(p, prefix + item.uid + ":story", "Read the whole story", item.uid, "whole-story");
  }
}

function nowRows(parent, page, prefix, compact = page?.compact, hideGuardian = false, grouped = false) {
  if (!page?.items?.length || !known) element("small", parent, known ? "No work" : "Not known");
  let workHeading = false;
  for (const id of page?.items || []) {
    const item = workById.get(id);
    if (!item) continue;
    if (item.session) {
      windowStory(parent, item, prefix);
      continue;
    }
    const {time, late, accountColor, color, runKind} = display[id];
    if (folded && grouped && !workHeading) {
      element("h3", parent, "Work", "now-part");
      workHeading = true;
    }
    const tile = folded ? element("div", parent, null, "run-inline") : parent;
    const place = item.task_key ? project(item.project)?.id : null;
    const row = opener(tile, prefix + id, null, id, compact || folded ? "r short" : "r", place);
    row.setAttribute("aria-label", [runKindLabel(runKind), itemTitle(item), item.intent, guardian(item.guardian), item.account, time, late].filter(Boolean).join(" · "));
    if (runKind) row.append(runSign(runKind));
    const text = element("span", row, null, "tx");
    element("b", text, itemTitle(item)).title = itemTitle(item);
    if (!compact && !folded && item.intent) element("small", text, item.intent).title = item.intent;
    if (!hideGuardian) element("span", row, guardian(item.guardian), "gu");
    const account = element("span", row, null, "ac");
    accountDot(account, accountColor);
    account.append(item.account || "");
    const clock = element("span", row, time, "tm " + (late ? "late" : ["danger", "low"].includes(color) ? color : "muted"));
    if (!folded && !compact && late) element("small", clock, late);
    if (folded) inPlace(row, prefix, expanded => {
      if (!expanded) return;
      inlinePlace = place;
      runPanel(item, tile);
    });
  }
}

function nowSection(parent, page, focused = false) {
  const running = page?.running ? page.running + " running" : "";
  const first = !!running && (focused || selection === "all");
  const fold = focused && !folded ? parent : folding(parent, "now", "Now", running || (known ? page?.items?.length || "quiet" : "?"), running ? "running" : "muted", first);
  const card = element("section", fold, null, focused ? "guardian-now" : undefined);
  const heading = element("h2", card, "Now");
  if (running) element("span", heading, running);
  return card;
}

function nowGroups(parent, groups, compact, focused = false) {
  for (const {id, name, roadmap, now = {}} of groups) {
    const key = focused ? "group:" + id.replace(/^project:/, "") : id || "none";
    if (folded) {
      const card = element("div", parent, null, "now-inline");
      const cardId = "card:" + (focused && id.startsWith("project:") ? id.slice(8) : key);
      const head = button(card, cardId, null, null, "now-title");
      const line = element("span", head, null, "split");
      element("b", line, name);
      const late = now.items?.filter(id => display[id]?.late).length;
      const count = element("small", line);
      if (late) element("span", count, late + " late !", "low");
      count.append(!known ? "Not known" : now.running ? now.running + " running" : "nothing running");
      inPlace(head, "now-projects", expanded => {
        if (!expanded) {
          const preview = now.items?.map(id => {
            const item = workById.get(id);
            return display[id]?.storyLine || (item && (focused ? itemTitle(item) : item.intent));
          }).find(Boolean);
          if (preview) element("small", head, preview, "project-line");
          return;
        }
        nowRows(card, now, key + "/", compact, focused, true);
        if (id) button(card, "open:" + id, "Open " + name, () => choose(id), "overview-link");
      });
      continue;
    }
    const value = now.running ? now.running + " running" : known ? now.items?.length || "quiet" : "?";
    const place = focused ? folding(parent, key, name, value, now.running ? "running" : "muted", !!now.running) : parent;
    const card = element(focused ? "section" : "div", place, null, "pr");
    const title = element("h3", card);
    if (id) button(title, "card:" + (focused ? id.slice("project:".length) : id), name, () => choose(id));
    else title.textContent = name;
    if (roadmap) element("small", card, roadmap);
    nowRows(card, now, key + "/", compact, focused);
  }
}

function timeline(parent, label, value, stage, color = stage === "past" ? "done" : stage === "current" ? "running" : "muted") {
  const row = element("li", parent, null, stage === "current" && color === "low" ? "current low" : stage);
  split(row, label, value, color);
  return row;
}

function workPanel(item) {
  if (!item.session) return runPanel(item);

  title("Conversation", itemTitle(item));
  if (item.intent) element("div", details, item.intent, "reason");
  const {label, color, storyAge, reasons = []} = display[item.uid];
  element("div", details, label, color);
  if (item.story) {
    element("div", details, "Story · " + (storyAge || ""), "label");
    storyParagraphs(element("div", details, null, "conversation-story"), item.story);
  }
  for (const reason of reasons) {
    const group = element("div", details, null, "conversation-reason");
    element("div", group, reason.title, reason.color);
    for (const text of reason.items || []) element("div", group, text, "reason");
  }
  const facts = element("div", details, null, "facts");
  const who = element("div", facts);
  element("small", who, "Guardian", "muted");
  element("span", who, guardian(item.guardian), "guardian");
  const account = element("div", facts);
  element("small", account, "Account", "muted");
  account.append(item.account);
  element("div", details, "Last activity · " + date(item.last_activity), "label");
  element("div", details, item.projects.map(path => project(path)?.name || path).join(", ") || "No project", "project");
}

function runPanel(item, parent = details) {
  const {runKind, badge, badgeColor, model, effort, elapsed, belongsTo, taskLabel, taskMilestone} = display[item.uid];
  const name = itemTitle(item);
  const inline = parent !== details;
  if (!inline) addresses.at(-1).title = name;
  const panel = element("div", parent, null, "new");
  const head = element("div", panel, null, "task-head");
  const kind = element("span", head);
  if (runKind) kind.append(runSign(runKind));
  kind.append(runKindLabel(runKind));
  element("span", head, item.account, "model");
  const modelLabel = element("span", head, model, "model");
  if (effort) {
    modelLabel.append(inline ? " " : ", ");
    element("span", modelLabel, effort, "level");
  }
  if (!inline) {
    element("span", head, badge, "pill " + badgeColor);
    element("h3", panel, name).id = "title";
  }
  if (item.intent) element("p", panel, item.intent, "purpose");

  const life = element("div", panel, null, "part");
  const running = active(item);
  const expected = item.expected_minutes;
  const role = item.state === "overdue" ? "low" : "running";
  if (!folded) {
    const summary = split(life, "Progress");
    const estimate = expected ? expected + " expected" : "No estimate";
    if (item.ended) element("span", summary, "Took " + elapsed + " min · " + estimate, "muted");
    else if (running) {
      const total = element("span", summary, null, "muted");
      element("b", total, elapsed + " min" + (role === "low" ? " !" : ""), role);
      total.append((expected ? " of " : " · ") + estimate);
    }
  }
  if (running && !item.ended) progress(life, elapsed, expected, role);
  const line = element("ol", life);
  if (!inline || item.requested !== item.started) timeline(line, "Given to " + item.account, date(item.requested), "past");
  if (item.started || item.ended || running) {
    timeline(line, running ? (item.started ? "Running since" : "Starting") : "Started",
      item.started ? date(item.started) : "Not started", running ? "current" : item.started ? "past" : "", running ? role : item.started ? "done" : "muted");
  }
  const guardianName = guardian(item.guardian);
  if (item.ended) {
    timeline(line, badge, date(item.ended), "past", badgeColor).className = "past " + badgeColor;
    if (item.started) timeline(line, guardianName + " reads the result", "next", "");
  } else if (running && expected) {
    timeline(line, "Expected end", date(Date.parse(item.started || item.requested) + expected * 60000), "");
  }

  if (!inline) {
    const facts = element("div", panel, null, "facts");
    const who = element("div", facts);
    element("small", who, "Guardian", "muted");
    element("span", who, guardianName, "guardian");
    const belongs = element("div", facts);
    element("small", belongs, "Belongs to", "muted");
    belongs.append(belongsTo);
  }
  if (taskMilestone) {
    const part = element("div", panel, null, "part");
    const roadmap = data.project.roadmap;
    const [goalId] = taskMilestone.slice("milestone:".length).split("/");
    const goal = roadmap.goals.find(item => item.id === goalId);
    const milestone = (goal ? goal.milestones : roadmap.milestones)?.find(item => milestoneKey(item) === taskMilestone);
    if (inline && milestone) {
      const link = opener(part, taskMilestone, null, taskMilestone, "overview-link milestone-link", data.project.id + "/goals/" + taskMilestone);
      const facts = split(link, "Milestone", taskLabel.replace(milestone.title + " · ", ""), "muted");
      facts.classList.add("milestone-kind");
      element("b", link, milestone.title);
    } else {
      element("div", part, taskLabel, "label");
      description(part, milestone?.description);
      for (const task of milestone?.tasks || []) taskRow(part, task, item.task_key.split("/")[1]);
    }
  }
  if (inline || !item.task_key) return;
  const others = work.filter(other => other !== item && other.project === item.project && other.task_key === item.task_key);
  if (others.length) element("div", panel, "Other runs for this task", "label");
  for (const other of others) workCard(element("div", panel, null, "tile"), other);
}

const sendingAnswers = new Set(), replacedAnswers = new Map(), changedAnswers = new Set();
let answerNotice, canAnswer;
const questionChanged = "The question has changed. Nothing was sent.";

function needAnswers(parent, need, inPanel = false) {
  const row = element("div", parent, null, "answers");
  if (canAnswer && changedAnswers.has(need.id)) {
    element("span", row, questionChanged, "changed").setAttribute("role", "status");
  }
  const reply = sentAnswers?.[need.id];
  if (!need.answers?.length) {
    element("span", row, "Answer in your Guardian's chat or in a channel that takes orders.", "note");
  } else if (reply) {
    const name = guardian(need.guardian);
    row.setAttribute("role", "status");
    element("span", row, "✓ " + reply.answer, "said");
    element("span", row, reply.state !== "new" ? name + " has read it and goes on." : need.chat_closed
      ? "Sent. " + name + " reads it when its window is open again." : "Sent to " + name, "note");
  } else if (!canAnswer) {
    element("span", row, "This token may only read. Answer in your Guardian's chat or in a channel that takes orders.", "note");
  } else if (!sentAnswers) {
    element("span", row, "Legion cannot read your answers right now.", "note");
  } else {
    row.setAttribute("role", "group");
    row.setAttribute("aria-label", need.text);
    need.answers.forEach((answer, number) => {
      const id = (inPanel ? "detail:" : "") + "answer:" + need.id + "/" + number;
      button(row, id, answer, () => sendAnswer(need, number), number ? undefined : "first").disabled = sendingAnswers.has(need.id);
    });
  }
}

async function sendAnswer(need, number) {
  if (sendingAnswers.has(need.id)) return;
  const opening = attempt;
  const seen = new Set(data.needs.map(question => question.id));
  sendingAnswers.add(need.id);
  changedAnswers.delete(need.id);
  if (answerNotice?.need.id === need.id) answerNotice = null;
  setNotice("");
  draw();
  let reply;
  try {
    const body = JSON.stringify({need:need.id, answer:number, confirmed:need.confirmed});
    reply = await request("/dashboard/answer", key, {method:"POST", referrerPolicy:"same-origin", body});
    if (opening !== attempt) return;
    if (reply.status === 404) replacedAnswers.set(need, seen);
    else if (reply.status === 409) {
      const first = await reply.json();
      if (opening !== attempt) return;
      answerNotice = {need, refused:true, text:first.detail};
    } else if (reply.status !== 204) throw new Error();
  } catch {
    const unknown = !reply || (outside && reply.status >= 500 && reply.status < 600);
    const text = unknown ? "Legion does not know yet whether the answer was sent." : "The answer could not be sent. Try again.";
    if (opening === attempt) answerNotice = {need, text, postStopped:!unknown && reply?.status === 503};
  } finally {
    if (opening === attempt) {
      sendingAnswers.delete(need.id);
      setNotice();
      previous = undefined;
      navigate();
    }
  }
}

function redrawChangedAnswers(needs) {
  for (const id of changedAnswers) if (!needs.some(need => need.id === id)) changedAnswers.delete(id);
  for (const [old, seen] of replacedAnswers) {
    const changes = needs.filter(need => need.session === old.session && (!seen.has(need.id) || need.id === old.id));
    const replacement = changes.find(need => need.id === old.id) ?? (changes.length === 1 ? changes[0] : null);
    const opened = addresses.find(address => address.id === "need:" + old.id);
    for (const [list, id] of inlineItems) if (id === "need:" + old.id) {
      if (replacement) inlineItems.set(list, "need:" + replacement.id);
      else inlineItems.delete(list);
    }
    if (replacement) {
      changedAnswers.add(replacement.id);
      if (opened) opened.id = opened.source = "need:" + replacement.id;
    } else {
      if (opened) closePanel(false);
      setNotice(changes.length ? questionChanged : "This question is no longer there. Nothing was sent.");
    }
  }
  replacedAnswers.clear();
}

function needTile(parent, need, inline = false) {
  if (need.details) element("p", parent, need.details, "why");
  if (need.link) {
    const link = element("a", element("p", parent), need.link);
    link.href = need.link;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
  }
  needAnswers(parent, need, true);
  if (inline) {
    const by = element("div", parent, null, "need-by");
    element("span", by, guardian(need.guardian), "guardian");
    by.append(" asked · confirmed " + (display["need:" + need.id]?.age || date(need.confirmed)));
    return;
  }
  const facts = element("div", parent, null, "facts");
  const who = element("div", facts);
  element("small", who, "Guardian", "muted");
  element("span", who, guardian(need.guardian), "guardian");
  const asked = element("div", facts);
  element("small", asked, "Last confirmed", "muted");
  element("span", asked, display["need:" + need.id]?.age || date(need.confirmed));
}

function letterCount(n) {
  return count(n, "letter") + (n === 1 ? " needs you" : " need you");
}

function inboxPanel(name, letters) {
  title("Inbox" + (name ? " · " + name : ""), letters ? letterCount(letters.length) : "Not known");
  for (const letter of letters || []) {
    const card = element("div", details, null, "inbox-letter");
    const to = letter.guardian ? guardian(letter.guardian) : projectById(letter.project)?.name || "Unassigned";
    element("b", card, (letter.sender || "Unknown sender") + " → " + to, "guardian");
    element("div", card, "Written " + date(letter.saved_at * 1000), "meta");
    element("div", card, letter.reason, "owner");
  }
  element("div", details, "Read, give or delete a letter", "label");
  element("div", details, "In legion, page Inbox", "reason");
}

const letterAnswer = "To answer, give or delete it, open Inbox in legion.";

function letterWait(letter) {
  const age = display["letter:" + letter.id]?.age;
  if (!age || age === "just now") return age ? " · " + age : "";
  return " · waits " + (age === "yesterday" ? "1 day" : age.replace(/ ago$/, ""));
}

function letterHeading(parent, letter) {
  element("span", parent, letter.sender || "Unknown sender", "guardian");
  parent.append(" → " + (projectById(letter.project)?.name || "Unassigned"));
}

async function readLetter(id) {
  try {
    const reply = await request("/dashboard/letter?" + new URLSearchParams({id}), key);
    if (reply.status === 404) return {problem:"This letter is gone."};
    const result = await reply.json();
    if (typeof result.text === "string") return result;
    if (result.detail) return {problem:result.detail};
  } catch {
    // A connection or response failure leaves the beginning available.
  }
  return {problem:"Could not read this letter. Try again."};
}

function letterBody(text, heading) {
  const first = text.split(/\r\n?|\n/, 1)[0];
  return heading && first === heading ? text.slice(first.length).replace(/^[\r\n]+/, "") : text;
}

function letterPanel(address) {
  const {letter} = address;
  const page = element("article", details, null, "letter-page");
  element("h2", page, letter.first_line || "Letter").id = "title";
  const written = "Written " + date(letter.saved_at * 1000);
  element("p", page, written + letterWait(letter), "muted");
  if (letter.guardian) element("p", page, "To " + guardian(letter.guardian), "muted");
  const body = element("p", page, address.text ?? letterBody(letter.start ?? "", letter.first_line), "letter-text");
  const status = element("p", page, address.text === undefined ? "Reading…" : "", "muted");
  status.setAttribute("role", "status");
  element("p", page, letterAnswer, "muted");
  if (address.text !== undefined) return;
  (address.reading ||= readLetter(letter.id)).then(({text, problem}) => {
    if (text !== undefined) body.textContent = address.text = text ? letterBody(text, letter.first_line) : "This letter has no text.";
    status.textContent = problem || "";
  });
}

function inboxWidget(parent, group = null) {
  const letters = lettersFor(group);
  const fold = folding(parent, "inbox", "Inbox", letters ? letters.length : "?", "muted");
  const card = folded ? element("section", fold) : widget(fold, "inbox", "Inbox");
  if (!folded && letters?.length) element("span", card.querySelector("h2"), letters.length, "owner");
  for (const letter of letters || []) {
    if (folded) {
      const id = "letter:" + letter.id;
      const row = element("div", card, null, "letter-row need-inline");
      const head = button(row, id, null, null, "need-title");
      element("b", head, letter.first_line || "Letter");
      const line = element("small", head);
      letterHeading(line, letter);
      line.append(letterWait(letter));
      inPlace(head, "letters", open => {
        if (!open) return;
        const body = element("div", row, null, "need-body");
        const start = letter.start == null ? "The start of this letter is unavailable." : letterBody(letter.start, letter.first_line);
        element("p", body, start, letter.more ? "letter-start" : null);
        if (letter.more) {
          const source = "whole-" + id;
          button(body, source, "Open the whole letter", () => openDetail({id, source, letter}), "overview-link");
        } else element("small", body, "Written " + date(letter.saved_at * 1000, true) + ". " + letterAnswer, "need-by");
      });
      continue;
    }
    const where = projectById(letter.project);
    const label = group?.path && letter.guardian ? "Letter to " + guardian(letter.guardian) : where ? "Letter in " + where.name : "Letter";
    split(opener(card, "letter:" + letter.id, null, undefined, "row"), label, "needs you", "owner");
  }
  if (!letters?.length) element("div", card, letters ? "No letters need you" : "Not known", "muted");
}

function needsPanel(heading, needs) {
  title("Needs you", heading);
  for (const need of needs) {
    const tile = element("div", details, null, "tile");
    element("h4", tile, need.text);
    const project = projectById(need.project);
    if (project) element("div", tile, project.name, "meta");
    needTile(tile, need);
  }
}

function overviewNeedsWidget(parent, group) {
  const lines = itemsOf(data.needs, group);
  const needs = lines.filter(need => !need.older);
  const older = lines.filter(need => need.older);
  const own = group && !group.path;
  const letters = lettersFor(group);
  const desktopLetters = own && !folded ? letters || [] : [];
  const amount = needs.length + desktopLetters.length;
  if (!amount && !letters?.length) element("p", parent, own && letters ? "Nothing needs you · no letters" : "Nothing needs you", "calm");
  if (amount) {
    const fold = folding(parent, "needs-you", "Needs you", amount, "owner");
    const card = element("section", fold, null, "ask");
    const heading = element("h2", card);
    if (needs.length && !desktopLetters.length) opener(heading, "needs-you", "Needs you");
    else heading.textContent = "Needs you";
    element("span", heading, amount);
    for (const need of needs) {
      const project = (own || !group) && projectById(need.project);
      const id = "need:" + need.id;
      if (folded) {
        const row = element("div", card, null, "need-inline");
        inPlace(button(row, id, need.text, null, "need-title"), "needs", expanded => {
          if (!expanded) return;
          const body = element("div", row, null, "need-body");
          const project = projectById(need.project);
          if (project && !group?.path) element("small", body, project.name);
          needTile(body, need, true);
        });
        continue;
      }
      const row = element("div", card, null, "q ans row");
      const open = opener(row, id);
      element("b", open, need.text);
      if (project) element("small", open, project.name);
      element("span", row, own ? display[id].age : guardian(need.guardian), "gu");
      needAnswers(row, need);
    }
    for (const letter of desktopLetters) {
      const id = "letter:" + letter.id;
      const row = opener(card, id, null, id, "q");
      const text = element("span", row);
      element("b", text, "Letter from " + (letter.sender || "Unknown sender"));
      element("small", text, "Inbox · " + letter.reason);
      element("span", row, display[id].age, "gu");
      element("span", row, "›", "ch").setAttribute("aria-hidden", "true");
    }
  }
  if (own && (!letters || folded && letters.length)) inboxWidget(parent, group);
  if (older.length) {
    const text = count(older.length, "older line");
    opener(parent, "older", text, "older", "row muted");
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

function packLinks(packs = [], parent = details) {
  if (packs.length) element("h4", parent, "Artifacts", parent === details ? "muted" : "label");
  for (const {title, address, file_count} of packs) {
    const id = "pack:" + address;
    const open = () => choose("project:" + address.slice(0, address.lastIndexOf("/")), {id, source:id});
    const link = button(parent, "work-pack:" + address, null, open, "work-detail goal-pack");
    link.append($("#kind-folder").content.cloneNode(true));
    element("span", link, title);
    if (file_count != null) element("small", link, file_count, "muted");
  }
}

function taskKey(task) {
  return "task:" + task.goalId + "/" + task.milestoneId + "/" + task.id;
}

function childOpener(parent, id, text, place = data.project.id + "/goals/" + id, style = "work-detail") {
  return opener(parent, "detail:" + id, text, id, style, place);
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

function workDetail(id) {
  if (!id || !projectView) return;
  const [kind, key] = id.split(":");
  if (!key || !["goal", "milestone", "task"].includes(kind)) return;
  const [goalId, milestoneId] = key.split("/");
  const entry = projectView.goals?.[goalId], roadmap = data.project.roadmap;
  const goal = entry && roadmap.goals.find(item => item.id === goalId);
  if (kind === "goal") return goal && (() => folded ? phoneRoadmapDetail(goal, id, projectView.goals_page.preview) : goalPanel(goal, entry));
  const milestone = (goal ? goal.milestones : roadmap.milestones)?.find(item =>
    item.goalId === goalId && item.id === milestoneId && item.status !== "dropped");
  if (kind === "milestone") return milestone && (() => folded ? phoneRoadmapDetail(milestone, id, projectView.goals_page.milestone) : milestonePanel(goal, milestone));
  const task = (milestone?.tasks || roadmap.tasks).find(item => taskKey(item) === id);
  if (task) return () => taskPanel(task, milestone);
}

function phoneRoadmapDetail(item, id, opened) {
  const preview = element("div", details, null, "roadmap-detail goal-preview");
  element("h3", preview, item.title).id = "title";
  if (opened?.id === id) goalsPreview(preview, opened, id);
  else element("p", preview, "Loading…", "muted");
}

// Undefined means the reading cannot settle this address yet. Null means it is gone.
function detailFor(address) {
  const {id} = address;
  const splitAt = id.indexOf(":");
  const kind = splitAt < 0 ? id : id.slice(0, splitAt), key = id.slice(splitAt + 1);
  const group = currentOwner();
  if (kind === "run" || kind === "chat") {
    const item = workById.get(id);
    return item ? () => workPanel(item) : known ? null : undefined;
  }
  if (kind === "inbox" || kind === "letter") {
    if (folded && address.letter) return () => letterPanel(address);
    const letters = lettersFor(group);
    if (!letters && panel.open) return;
    if (kind === "letter" && !address.letter) {
      const letter = letters?.find(letter => letter.id === key);
      if (!letter) return null;
      if (folded) {
        address.letter = letter;
        return () => letterPanel(address);
      }
    }
    return () => inboxPanel(group?.name, letters);
  }
  if (["need", "needs-you", "older"].includes(kind)) {
    const needs = itemsOf(data.needs, group).filter(need => kind === "need" ? need.id === key : Boolean(need.older) === (kind === "older"));
    if (kind === "need" && needs.length) return () => {
      const [need] = needs;
      const project = projectById(need.project);
      title("Needs you" + (project ? " · " + project.name : ""), need.text);
      needTile(details, need);
    };
    if (needs.length) return () => needsPanel(kind === "older" ? count(needs.length, "older line") : needsText(needs.length), needs);
    return data.problems.some(problem => problem.about === "sessions") ? undefined : null;
  }
  if (kind === "account") {
    const [guardianId, tool, ...name] = key.split(":");
    const account = name.join(":");
    const runs = work.filter(item => !item.session && active(item) && item.guardian === guardianId && item.tool === tool && item.account === account);
    return runs.length ? () => accountWorkPanel(account, runs) : known ? null : undefined;
  }
  if (kind === "limits") return quotaFailed ? undefined : quota?.subscriptions?.length === 0 ? null : limitsPanel;
  if (!projectView) return;
  return workDetail(id) || (projectView.goals_page.read_failed ? undefined : null);
}

function missingItemNotice(address) {
  const kind = address.id.split(":")[0];
  const names = {backlog:"backlog item", goal:"goal", milestone:"milestone", task:"task", run:"run", chat:"conversation", letter:"letter", need:"request", account:"account", file:"file"};
  const name = address.title ? '"' + address.title + '"' : "This " + (names[kind] || "item");
  if (kind === "backlog") return name + " is no longer in the Backlog. Look for it in Goals or History.";
  if (["goal", "milestone", "task"].includes(kind)) return name + " is no longer in Goals. Look for it in History.";
  return name + " is no longer shown.";
}

function drawPanel(previousPreview) {
  const kept = renderDetail(previousPreview);
  drawPhoneBar();
  return kept;
}

function renderDetail(previousPreview) {
  queueMicrotask(syncDetailHistory);
  if (selection.endsWith("/backlog")) return drawListPreview(projectView?.backlog, backlogPreview, previousPreview);
  if (selection.endsWith("/goals")) return drawListPreview(projectView?.goals_page, goalsPreview, previousPreview, goalOpening);
  if (selection.endsWith("/history")) return drawListPreview(historyPage, historyPreview, previousPreview, historyOpening);
  if (selection.endsWith("/documents")) return drawListPreview(documentsPage, fileListPreview, previousPreview, fileOpening);
  if (selection.endsWith("/artifacts")) return drawListPreview(artifacts, fileListPreview, previousPreview, fileOpening);
  view.querySelector("[data-selected]")?.removeAttribute("data-selected");
  let notice;
  while (addresses.length) {
    const address = addresses.at(-1), detail = detailFor(address);
    if (detail !== null) {
      find(addresses[0].source)?.closest(".row, .work, .it, .r, .q")?.setAttribute("data-selected", "");
      if (detail) showPanel(detail);
      if (notice) setNotice(notice);
      return true;
    }
    notice ||= missingItemNotice(address);
    if (addresses.length === 1) {
      closePanel(false);
      setNotice(notice);
      return false;
    }
    addresses.pop();
    panel.scrollTop = 0;
  }
  return true;
}

function ownerWords(id) {
  const shelf = data.project.id + "/goals";
  if (!folded) button(details, "show-in-goals", "View in Goals", () => choose("project:" + shelf, {id, place:shelf + "/" + id, source:id}), "work-detail");
  const words = projectView?.opened_words;
  if (words?.id !== id || readPlace() !== shelf + "/" + id) return;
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

function taskPanel(task, milestone) {
  title(milestone ? `Task ${task.id} · ${milestone.title}` : `Small request ${task.id}`, task.title);
  element("div", details, task.status, roles[task.status]);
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

const pageNames = {goals:"Goals", backlog:"Backlog", documents:"Documents", artifacts:"Artifacts", history:"History"};
const searchForm = text => text.toLowerCase().normalize("NFC");
const packSearch = element("input", view, null, "pack-search");
packSearch.dataset.id = "pack-search";
packSearch.setAttribute("aria-label", "Search");
packSearch.placeholder = "Find by name or #tag";
packSearch.hidden = true;
packSearch.oninput = filterPacks;

function filterPacks() {
  if (!packEmpty) return;
  const words = searchForm(packSearch.value).split(/[\p{White_Space}\x1c-\x1f]+/u).filter(Boolean);
  for (const [pack, row] of packRows) {
    const text = searchForm(pack.searchText || pack.title + " " + (pack.subtitle || ""));
    row.hidden = !words.every(word =>
      pack.tags && word.startsWith("#") ? pack.searchTags?.some(tag => searchForm(tag).startsWith(word.slice(1))) : text.includes(word));
  }
  const noResults = words.length > 0 && !packRows.some(([, row]) => !row.hidden);
  packEmpty.hidden = !noResults || !packRows.length;
  packEmpty.textContent = "Nothing found.";
}

function artifactsView() {
  const {rows = [], problems = []} = artifacts;
  const tags = element("span", view, null, "pack-tags");
  for (const tag of [...new Set(rows.flatMap(pack => pack.searchTags || []))].sort()) {
    button(tags, "tag:" + tag, "#" + tag, () => {
      packSearch.value = "#" + tag;
      packSearch.focus();
      filterPacks();
    }, "pack-tag");
  }
  for (const problem of problems) element("div", view, problem.message, "low");
  listView(artifacts, "artifacts", (list, pack) => {
    const row = element("div", list, null, "pack-row");
    // Pinning stays on the owner's computer.
    if (outside) return row;
    const star = button(row, "pin:" + pack.address, null, event => {
      if (event.detail < 2) return pinPack(pack, event.detail === 0);
    }, "pack-pin");
    star.append($("#kind-star").content.cloneNode(true));
    star.setAttribute("aria-label", "Pin " + pack.title);
    star.setAttribute("aria-pressed", String(pack.pinned));
    return row;
  }, tags);
}

async function pinPack(pack, keyboard) {
  const body = JSON.stringify({place:pack.address, pinned:!pack.pinned});
  try {
    const reply = await request("/dashboard/pin", key, {method:"POST", referrerPolicy:"same-origin", body});
    if (reply.status !== 204) throw new Error();
    setNotice("");
    pinFocus = keyboard ? "pin:" + pack.address : null;
    navigate();
  } catch {
    setNotice("The pin could not be saved. Try again.");
  }
}

function fileListPreview(preview, row, id, heading) {
  const meta = element("p", preview, [row.value, row.date].join(" · "), "muted");
  if (row.usedBy?.length) element("span", meta, " · Used by ");
  row.usedBy?.forEach((user, index) => {
    if (index) element("span", meta, ", ");
    const parts = user.place.split("/"), shelf = parts.slice(0, 2).join("/");
    const id = parts[1] === "history" ? "history:" : parts[1] === "backlog" ? "backlog:" + parts[2] : parts.slice(2).join("/");
    button(meta, "artifact-user:" + user.place, user.title, () => choose("project:" + shelf, {id, place:user.place, source:id}), "artifact-user");
  });
  if (row.subtitle) element("p", preview, row.subtitle);
  const chosen = addresses[1];
  let file = row.files?.find(file => "file:" + file.address === chosen?.id);
  if (chosen?.restored && file?.kind === "page") {
    addresses.length = 1;
    file = undefined;
    remember();
  } else if (chosen && !file) {
    addresses.length = 1;
    remember();
    setNotice(missingItemNotice(chosen));
  }
  fileRows(row.files, preview, file);
  if (file) {
    if (folded) heading.textContent = file.name;
    showFile(file, preview);
  }
  else {
    releaseFileCopy(activeFile);
    activeFile?.body.remove();
    activeFile = null;
    element("p", preview, "Click a file to see it here.", "muted file-hint");
  }
}

const fileReadProblem = "{fileReadProblem}";

function fileRows(files, parent, selected) {
  const buttons = element("div", parent, null, "file-buttons");
  for (const file of files || []) {
    const id = "file:" + file.address, source = "detail:" + id, chosen = selected === file;
    const node = button(buttons, source, null, () => {
      setNotice("");
      if (folded) {
        addresses[0].scroll = parent.scrollTop;
        parent.scrollTop = 0;
      }
      if (chosen) addresses.splice(1);
      else addresses.splice(1, 1, {id, source, title:file.name});
      remember();
      previewScroll = parent.scrollTop;
      drawPanel();
      (folded ? phoneControl : find(source))?.focus({preventScroll:true});
    }, "file-button");
    node.append($("#kind-file-" + file.icon).content.cloneNode(true));
    element("span", node, file.name);
    element("small", node, file.sizeText);
    node.setAttribute("aria-pressed", String(chosen));
    if (chosen) {
      node.setAttribute("aria-label", "Close file: " + file.name);
      element("span", node, "×").setAttribute("aria-hidden", "true");
    }
  }
}

function showFile(file, parent) {
  if (activeFile?.address === file.address) {
    activeFile.scroller = parent;
    if (activeFile.body.parentElement !== parent) parent.append(activeFile.body);
    updateFile(file);
  } else {
    releaseFileCopy(activeFile);
    const body = element("div", parent, "Loading…", "file-content");
    activeFile = {...file, body, scroller:parent};
    readFile(activeFile);
  }
}

function updateFile(file) {
  if (activeFile.retry || activeFile.version !== file.version) {
    activeFile = {...activeFile, ...file};
    readFile(activeFile);
  }
}

async function readFile(file) {
  file.retry = false;
  try {
    const reply = await request("/dashboard/file?" + new URLSearchParams({place:file.address}), key);
    if (activeFile !== file) return;
    // Too large or not text: the answer says why. Any other failure reads as unreadable.
    if (reply.status === 413 || reply.status === 415) {
      const {detail} = await reply.json();
      if (activeFile !== file) return;
      replaceFile(file, {problem:detail});
      file.shown = false;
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
        if (activeFile === file) replaceFile(file, {problem:tag === "img" ? fileReadProblem : "Your browser cannot play this file."});
      };
      replaceFile(file, {}, media);
      file.objectUrl = URL.createObjectURL(copy);
      media.src = file.objectUrl;
      file.shown = true;
      return;
    }
    const answer = await reply.json();
    if (activeFile !== file) return;
    if (["page", "svg"].includes(file.kind) && /^dt-[0-9a-f]{64}$/.test(answer.box)) {
      const node = document.createElement(file.kind === "svg" ? "img" : "iframe");
      if (file.kind === "svg") {
        node.alt = file.name;
        node.className = "svg-image";
        node.onerror = () => {
          if (activeFile !== file) return;
          file.shown = false;
          replaceFile(file, {problem:fileReadProblem});
        };
      } else {
        node.title = file.name;
        node.setAttribute("sandbox", "allow-scripts");
      }
      node.src = "/dashboard/box?" + new URLSearchParams({page:answer.box});
      replaceFile(file, {}, node);
      file.shown = true;
    } else {
      replaceFile(file, answer);
      file.shown = Array.isArray(answer.parts);
    }
  } catch {
    if (activeFile !== file) return;
    if (file.shown) file.retry = true;
    else replaceFile(file, {problem:fileReadProblem});
  }
}

function releaseFileCopy(file) {
  if (!file?.objectUrl) return;
  URL.revokeObjectURL(file.objectUrl);
  delete file.objectUrl;
}

function replaceFile(file, answer, node) {
  const scroll = file.scroller.scrollTop;
  releaseFileCopy(file);
  file.body.textContent = answer.problem || "";
  if (node) file.body.append(node);
  else formattedText(file.body, answer);
  file.scroller.scrollTop = scroll;
}

function historyPreview(preview, row) {
  const openedFile = historyPage?.opened;
  const loaded = openedFile && openedFile.address === row.place;
  element("p", preview, row.meta, "muted");
  const lines = loaded ? openedFile.lines || [] : [];
  for (const line of [...(row.fallback || []), ...lines]) {
    if (line.parts) formattedText(line.role === "owner" ? element("div", preview, null, "list-quote") : preview, line);
    else element(line.role === "strong" ? "h4" : "div", preview, line.text, "history-text");
  }
  if (!loaded && row.place) element("p", preview, historyPage.failed === row.place ? historyPage.problem : "Loading…", "muted history-loading preview-loading");
  packLinks(row.packs, preview);
}

const rangeEditor = element("div", view, null, "history-range");
rangeEditor.hidden = true;
const dateInputs = ["From", "To"].map((label, index) => {
  const input = element("input", element("label", rangeEditor, label));
  input.type = "date";
  // Typing a year passes 0002, 0020 and 0202. They are not valid yet, so the list waits for the whole year.
  input.min = "1000-01-01";
  input.max = "9999-12-31";
  input.dataset.id = "date:" + index;
  input.oninput = applyRange;
  return input;
});

function matchesList(row) {
  if (listFilter !== "custom") return !row.tags || row.tags.includes(listFilter);
  const [from, to] = [...rangeDates].sort();
  return from <= row.day && row.day <= to;
}

function closeFilteredPreview(rows, returnFocus = true) {
  const row = rows.find(row => row.id === (addresses[0]?.root || addresses[0]?.id));
  if (row && !matchesList(row)) closePanel(true, returnFocus);
}

function applyRange() {
  const dates = dateInputs.map(input => input.validity.valid ? input.value : "");
  if (!dates.every(Boolean)) return;
  setNotice("");
  rangeDates = dates;
  closeFilteredPreview(historyPage.rows || [], false);
  draw();
}

function listView(page, name, wrap, tags) {
  const rows = page.rows || [], choices = page.filters || [];
  const history = name === "history", searchable = name === "artifacts" || name === "documents";
  const filters = choices.length ? element("div", view, null, "list-filters") : null;
  if (filters && !page.read_failed && !choices.some(filter => filter.id === listFilter)) {
    closeFilteredPreview(rows);
    listFilter = "all";
  }
  for (const filter of choices) {
    const node = button(filters, "filter:" + filter.id, filter.label, () => {
      setNotice("");
      if (filter.id === "custom" && !rangeDates.length) rangeDates = [page.today, page.today];
      listFilter = filter.id;
      closeFilteredPreview(rows);
      draw();
      find("filter:" + filter.id)?.focus({preventScroll:true});
    });
    node.setAttribute("aria-pressed", String(filter.id === listFilter));
    if (filter.count != null) element("span", node, filter.count);
  }
  if (folded && filters && tags) filters.append(tags);
  const kept = searchable && view.querySelector(".list-view");
  const list = kept ? kept.querySelector(".list-rows") : element("div", element("div", view, null, "list-view"), null, "list-rows");
  if (kept) {
    const children = [...view.children];
    kept.before(...children.slice(children.indexOf(kept) + 1));
    list.replaceChildren();
  }
  if (history && listFilter === "custom") {
    if (rangeEditor.hidden) dateInputs.forEach((input, i) => { input.value = rangeDates[i] ?? page.today; });
    if (folded) list.parentElement.before(rangeEditor);
    else rangeEditor.before(...[...view.children].filter(child => child !== rangeEditor && child !== packSearch));
    rangeEditor.hidden = false;
  }
  if (history) list.parentElement.setAttribute("data-history", "");
  const visible = rows.filter(matchesList);
  if (!visible.length) {
    const unfiltered = history ? !rows.length : listFilter === "all";
    const unknown = page.read_failed && (!history || !rows.length);
    element("p", list, page.message || (unknown ? "Not known" : unfiltered ? page.empty || "No open items" : "No matching items"), "muted");
  }
  let group = "", parent = list;
  for (const row of visible) {
    if (row.group && row.group !== group) {
      group = row.group;
      parent = element("section", list, null, "list-group");
      if (row.day) parent.dataset.day = row.day;
      element("small", element("h2", parent, row.group_label || group), row.group_date || visible.filter(item => item.group === group).length);
    }
    const node = button(wrap ? wrap(parent, row) : parent, row.id, null, () => {
      if ((addresses[0]?.root || addresses[0]?.id) === row.id) return closePanel();
      previewScroll = 0;
      openDetail({id:row.id, place:row.place, source:row.id, title:row.title});
      remember();
      find("close-preview")?.focus({preventScroll:true});
    }, "it" + (wrap ? " pack-open" : name === "goals" ? " goal-state " + row.mark : row.value === "removed" ? " off" : ""));
    node.setAttribute("aria-expanded", "false");
    if (wrap) element("span", node);
    else node.append($("#kind-" + row.mark).content.cloneNode(true));
    if (searchable) packRows.push([row, wrap ? node.parentElement : node]);
    const text = element("span", node);
    element("b", text, row.title);
    const subtitle = element("small", text, row.subtitle);
    if (wrap && row.searchTags?.length) element("span", subtitle, row.searchTags.map(tag => "#" + tag).join("  "), "pack-row-tags");
    const state = element("span", node, null, "stt");
    element("span", state, row.value);
    if (row.tally || row.date) element("small", state, row.tally || row.date);
  }
  if (searchable) {
    packEmpty = element("p", list, null, "muted");
    filterPacks();
  }
}

function listOpening(page, address) {
  const opened = page.preview?.id === address.id ? page.preview : null;
  return {row:page.rows?.find(row => row.id === address.id), opened, waiting:page.read_failed && !opened};
}

function goalOpening(page, address) {
  const opened = page.requested === address.id ? (folded && page.milestone || page.preview) : null;
  if (opened) {
    address.root = opened.id;
    address.source = opened.id;
    address.title = opened.id === address.id ? opened.title : opened.lines.find(line => line.id === address.id)?.title || address.title;
  }
  return {row:page.rows?.find(row => row.id === (address.root || address.id)), opened,
    waiting:(!opened && (page.read_failed || page.requested !== address.id)),
    unavailable:page.requested === address.id && !opened,
    style:"goal-preview", target:opened && address.id !== opened.id ? "goal-preview:" + address.id : ""};
}

function historyOpening(page, address) {
  if (address.place && page.unavailable === address.place) return {unavailable:true};
  const row = page.rows?.find(row => row.id === address.id) ||
    (address.place && page.rows?.find(row => row.place === address.place && (address.id === "history:" || !row.legacy)));
  if (row) {
    address.id = address.source = row.id;
    remember();
  }
  return {row, opened:row, unavailable:true, waiting:address.place && page.failed === address.place || (!row && page.read_failed),
    problem:page.failed === address.place ? page.problem : ""};
}

function fileOpening(page, address) {
  const row = page.rows?.find(row => row.id === address.id);
  if (page.filters && row && !matchesList(row)) return {unavailable:false};
  const waiting = page.failed || page.problems?.some(problem => !problem.id || address.id.endsWith("/" + problem.id));
  return {row, opened:row, waiting, unavailable:true};
}

function markLargeButton(node) {
  const name = scrollBeforeLarge ? "Back to the list" : "Large view";
  node.title = name;
  node.setAttribute("aria-label", name);
  node.replaceChildren($(scrollBeforeLarge ? "#kind-smaller" : "#kind-larger").content.cloneNode(true));
}

function setLarge(open) {
  if (open === Boolean(scrollBeforeLarge)) return;
  const preview = view.querySelector(".list-preview");
  if (open && (!preview || narrow())) return;
  const blocks = open && preview.scrollTop > 0 ? [...preview.querySelectorAll(".file-content > .formatted-text > *")] : [];
  const heading = blocks.length ? preview.querySelector("h2") : null;
  const line = heading?.getBoundingClientRect().bottom;
  const reading = blocks.find(block => block.getBoundingClientRect().bottom > line);
  const before = reading && reading.getBoundingClientRect().top - line;
  if (open) scrollBeforeLarge = {preview:preview.scrollTop, main:main.scrollTop};
  document.body.classList.toggle("large-view", open);
  if (open) {
    // Reflow can change the height of the content above the visible text.
    if (reading) preview.scrollTop += reading.getBoundingClientRect().top - heading.getBoundingClientRect().bottom - before;
  } else {
    if (preview) preview.scrollTop = scrollBeforeLarge.preview;
    main.scrollTop = scrollBeforeLarge.main;
    scrollBeforeLarge = undefined;
  }
  const control = preview?.querySelector(".list-larger");
  if (control) markLargeButton(control);
}

function leaveLarge() {
  if (!scrollBeforeLarge || panel.open) return false;
  setLarge(false);
  find("large-view")?.focus({preventScroll:true});
  return true;
}

window.addEventListener("keydown", event => {
  if (event.key === "Escape" && !event.repeat && !event.defaultPrevented && leaveLarge()) event.preventDefault();
});

window.addEventListener("message", event => {
  if (event.data !== "legion:leave-large-view" || event.origin !== "null" || !event.source) return;
  if (event.source === activeFile?.body.querySelector("iframe")?.contentWindow) leaveLarge();
});

function drawListPreview(page, render, previousPreview = view.querySelector(".list-preview"), resolve = listOpening) {
  const address = addresses[0], list = view.querySelector(".list-view");
  if (!address || !list || !page) {
    setLarge(false);
    return true;
  }
  const opening = resolve(page, address);
  const {row, opened, waiting, unavailable, problem, style, target} = opening;
  const old = list.querySelector(".list-preview");
  const keep = previousPreview?.dataset.row === address.id;
  if (waiting && (keep || !row)) {
    if (keep) {
      if (!old) list.append(previousPreview);
      find(address.source)?.setAttribute("aria-expanded", "true");
      if (problem) {
        const message = previousPreview.querySelector(".preview-loading") || element("p", previousPreview, null, "muted preview-loading");
        message.textContent = problem;
      }
    }
    return true;
  }
  if ((!row && !opened) || (unavailable && !opened && !waiting)) {
    closePanel(false);
    if (unavailable !== false) setNotice(missingItemNotice(address));
    return false;
  }
  if (old?.dataset.row === address.id) previewScroll = old.scrollTop;
  // An attached file keeps its player or one-use frame through a redraw.
  const body = old && activeFile?.scroller === old && addresses[1]?.id === "file:" + activeFile.address ? activeFile.body : null;
  if (body) {
    for (const child of [...old.children]) if (child !== body) child.remove();
  } else if (old) list.removeChild(old);
  const selected = find(address.source);
  list.querySelector('[aria-expanded="true"]')?.setAttribute("aria-expanded", "false");
  selected?.setAttribute("aria-expanded", "true");
  const preview = body ? old : element("aside", list, null, "list-preview");
  if (style) preview.classList.add(style);
  const title = (folded && opened?.title) || row?.title || opened.title;
  if (row?.id === address.id) address.title = title;
  preview.dataset.row = address.id;
  preview.setAttribute("aria-label", title);
  const actions = element("div", preview, null, "list-actions");
  button(actions, "close-preview", "×", () => closePanel(), "list-close").setAttribute("aria-label", "Close preview");
  const larger = button(actions, "large-view", null, () => {
    setLarge(!scrollBeforeLarge);
    larger.focus({preventScroll:true});
  }, "list-larger");
  markLargeButton(larger);
  const heading = element("h2", preview, title);
  heading.onmousedown = event => { if (event.detail > 1) event.preventDefault(); };
  heading.ondblclick = () => setLarge(!scrollBeforeLarge);
  if (opened) render(preview, opened, address.id, heading);
  else element("p", preview, "Loading…", "muted");
  if (body?.parentElement === preview) body.before(...[...preview.children].filter(child => child !== body));
  preview.scrollTop = previewScroll;
  if (target && previousPreview?.dataset.target !== target) {
    const anchor = find(target);
    if (anchor) preview.scrollTop = anchor.offsetTop - (narrow() ? 0 : heading.offsetHeight);
  }
  if (target) preview.dataset.target = target;
  if (folded && !previousPreview && !old) phoneControl.focus({preventScroll:true});
  return true;
}

function backlogPreview(preview, opened) {
  element("p", preview, "Parked " + opened.day, "muted");
  for (const {label, text} of opened.sections || []) {
    if (!text?.parts?.length) continue;
    element("h4", preview, label);
    formattedText(label === "Your words" ? element("div", preview, null, "list-quote") : preview, text);
  }
  if (opened.error) element("p", preview, opened.error, "muted");
  packLinks(itemPacks(opened.id.slice("backlog:".length)), preview);
}

function goalsPreview(preview, opened, id) {
  element("p", preview, opened.kind + " · " + opened.status, "muted");
  if (opened.description) element("p", preview, opened.description);
  for (const [label, text] of [["Why it is paused", opened.pause], ["Waiting for", opened.waiting]]) {
    if (!text) continue;
    element("h4", preview, label);
    element("p", preview, text);
  }
  for (const {kind, title, state = "", notes = [], rail, tone, id:key} of opened.lines) {
    const inset = opened.kind === "Goal" && kind !== "milestone" && kind !== "note" && title !== "Milestones";
    const row = element("div", preview, null, "goal-part " + kind + (inset ? " inset" : "") + (rail ? " rail-" + rail : "") + " " + (tone || state.split(" ")[0]));
    if (key) row.dataset.id = "goal-preview:" + key;
    if (kind === "heading" || kind === "note") {
      element(kind === "note" ? "p" : inset || !folded && title !== "Milestones" ? "h5" : "h4", row, title, kind === "note" ? "muted" : "");
      continue;
    }
    element("i", row).setAttribute("aria-hidden", "true");
    const text = element("span", row, title);
    for (const note of notes) element("em", text, note);
    element("small", row, state);
  }
  const words = projectView.opened_words;
  if (words?.id === id) {
    if (words.error) element("p", preview, words.error, "muted");
    else {
      element("h4", preview, "Your words");
      formattedText(element("div", preview, null, "list-quote"), words.text);
    }
  }
  const packs = opened.pack_keys.flatMap(itemPacks);
  packLinks([...new Map(packs.map(pack => [pack.address, pack])).values()], preview);
  if (folded && opened.kind === "Milestone") {
    const goalId = id.slice("milestone:".length).split("/")[0];
    const goal = data.project.roadmap.goals.find(item => item.id === goalId);
    if (goal) {
      const shelf = data.project.id + "/goals", key = "goal:" + goalId;
      const link = button(preview, "part-of-goal", null,
        () => choose("project:" + shelf, {id:key, source:key, place:shelf + "/" + key}), "goal-link");
      const text = element("span", link);
      element("small", text, "Part of the goal");
      element("b", text, goal.title);
      element("i", link, "›").setAttribute("aria-hidden", "true");
    }
  }
}

function pageView(group, page) {
  const heading = element("header", view);
  if (page in pageNames) {
    button(heading, "list-parent", group.name, () => choose(groupId(group)), "list-parent");
    element("h1", heading, pageNames[page], "list-heading");
  } else element("b", heading, group.name + " › " + pageNames[page], "project");
  if (page === "artifacts" || page === "documents") {
    packSearch.before(...[...view.children].filter(child => child !== packSearch && child.className !== "list-view"));
  }
  if (page === "documents") {
    if (documentsPage) listView(documentsPage, page);
    return;
  }
  if (page === "artifacts") {
    if (artifacts?.owner === groupId(group).replace(/^project:/, "")) artifactsView();
    return;
  }
  if (data.project?.id !== group.id || !projectView) return;
  const {goals_page, backlog} = projectView;
  if (page === "history") {
    if (historyPage) listView(historyPage, page);
    else element("p", view, "Loading…", "muted");
    return;
  }
  if (page === "backlog") {
    listView(backlog, page);
    return;
  }
  for (const problem of goals_page.problems || []) element("p", view, problem, "muted");
  listView(goals_page, page);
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
  if (box.id === "milestones") {
    const card = element("section", fold, null, "in-work");
    element("span", element("h2", card, box.title.text), box.badge.text);
    for (const row of box.rows) {
      const slot = element("div", card, null, "row");
      const item = opener(slot, row.id, null, row.id, row.mark.role === "running" ? "ms on" : "ms", row.context);
      element("i", item).setAttribute("aria-hidden", "true");
      element("b", item, row.label.text);
      for (const note of row.notes || []) element("small", item, note.text.trimStart(), note.role === "low" ? "wait" : "");
    }
    if (box.footer) button(card, "milestones:more", box.footer.label.text, () => choose(box.footer.target), "more");
    return;
  }
  const card = element("section", fold, null, goal ? "goal" : "current-milestone");
  const render = workDetail(box.id);
  const heading = element("h2", card, goal && render ? null : box.title.text);
  if (goal && render) opener(heading, box.id, box.title.text, box.id, undefined, box.context);
  for (const intro of box.intro || []) {
    if (!goal && render && intro.role === "strong") opener(element("h3", card), box.id, intro.text, box.id, undefined, box.context);
    else element(intro.role === "strong" ? "h3" : "small", card, intro.text, intro.role === "low" ? "low" : "");
  }
  if (box.badge?.text && (goal || !folded)) element(goal ? "span" : "small", goal ? heading : card, box.badge.text);
  const line = box.timeline ? element("div", card, null, "line") : element("ul", card);
  if (box.timeline) line.style.gridTemplateColumns = "repeat(" + box.rows.length + ",minmax(0,1fr))";
  for (const row of box.rows) {
    const detail = workDetail(row.id);
    const style = box.timeline ? "m " + (row.stage === "current" ? "now" : row.stage || "future") : row.mark?.text ? "task " + row.mark.fallback : "milestone-note";
    const slot = element(box.timeline ? "div" : "li", line, null, style);
    const summary = style === "milestone-note" && row.value?.text ? row.label.text + " · " + row.value.text : row.label.text;
    const label = detail ? opener(slot, box.id + ":" + row.id, row.label.text, row.id, undefined, row.context)
      : (row.id === "more" || row.id === "more-done") && render ? opener(slot, box.id + ":" + row.id, row.label.text, box.id, undefined, box.context)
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

function overviewWorkList(parent, id, name, rows) {
  if (!rows.length) return;
  const card = element("section", folding(parent, id, name, rows.length, "muted", true), null, "in-work");
  element("h2", card, name);
  for (const {id, place, title, note, active} of rows) {
    const row = opener(element("div", card, null, "row"), id, null, id, active ? "ms on" : "ms", place);
    element("i", row).setAttribute("aria-hidden", "true");
    element("b", row, title);
    if (note) element("small", row, note);
  }
}

function columns() {
  const grid = element("div", view, null, "cols");
  return {left:element("div", grid), right:element("div", grid)};
}

function focusView(group) {
  view.className = "overview";
  if (group.path) {
    const projectDetails = data.project?.id === group.id && projectView;
    element("b", element("header", view), group.name, "project");
    overviewNeedsWidget(view, group);
    workProblems();
    const {left, right} = columns();
    const now = overview?.project?.find(entry => entry.id === groupId(group))?.now;
    nowRows(nowSection(left, now), now, "now/");
    if (!data.letters || lettersFor(group).length) inboxWidget(left, group);
    if (projectDetails) {
      if (folded) {
        const box = projectDetails.milestone;
        const roadmap = data.project.roadmap;
        const active = new Set([...roadmap.milestones, ...roadmap.goals.flatMap(goal => goal.milestones || [])]
          .filter(item => item.status === "active").map(milestoneKey));
        const milestones = box.id === "milestones" ? box.rows.map(row => ({
          id:row.id, place:row.context, title:row.label.text, note:row.notes?.[0]?.text.trim(), active:active.has(row.id),
        })) : box.id.startsWith("milestone:") && box.intro?.length ? [{
          id:box.id, place:box.context, title:box.intro[0].text, note:box.badge?.text, active:active.has(box.id),
        }] : [];
        overviewWorkList(right, "milestone", "Milestones in work", milestones);
        const goals = projectDetails.goals_page.rows.filter(row => row.id.startsWith("goal:") && row.mark === "work");
        overviewWorkList(view, "goals", "Goals in work", goals.map(row => {
          const tally = /^\d+ of \d+/.test(row.tally) ? row.tally + " done" : row.tally;
          return {id:row.id, place:row.place, title:row.title, note:[row.value === "Waiting" && "waiting", tally].filter(Boolean).join(" · "),
            active:row.value !== "Waiting"};
        }));
      } else {
        roadmapOverview(right, projectDetails.milestone);
        for (const box of projectDetails.top) roadmapOverview(view, box, true);
      }
    } else {
      const status = roadmapStatus(group.id);
      for (const [parent, id, name] of [[right, "milestone", "Milestone in work"], [view, "goal", "Goal"]]) {
        const card = element("section", folding(parent, id, name, status, "muted"));
        element("h2", card, name);
        element("small", card, status);
      }
    }
  } else {
    view.className = "overview guardian-overview";
    const head = element("header", view, null, "who");
    element("h1", head, group.name, "guardian");
    if (guardianRepairs.ids?.includes(group.id)) element("div", head, guardianRepairs.detail, "muted");
    overviewNeedsWidget(view, group);
    workProblems();
    const {left, right} = columns();
    const items = workFor(group);
    const windows = items.filter(item => item.session);
    if (windows.length) {
      const card = element("section", folding(left, "windows", "Windows", windows.length, "muted"), null, "windows");
      element("span", element("h2", card, "Windows"), windows.length);
      for (const item of windows) windowStory(card, item, "window/", true);
    } else element("p", left, known ? "No open window." : "Open windows not known.", "calm");
    const runs = items.filter(item => !item.session);
    const guardianNow = overview?.guardian?.find(entry => entry.id === groupId(group))?.now;
    const now = nowSection(left, guardianNow, true);
    const groups = [...data.projects, null].flatMap(p => {
      const rows = runs.filter(item => inProject(item, p));
      if (!rows.length) return [];
      return [{id:p ? groupId(p) : "", name:p?.name || "No project", roadmap:p && heading(p), now:{items:rows.map(item => item.uid), running:rows.filter(active).length}}];
    });
    nowGroups(now, groups, guardianNow?.compact || false, true);
    if (!runs.length) element("small", now, known ? "No work" : "Not known");
    accountsAtWork(right, (overview?.accounts || []).filter(entry => entry.guardian === group.id), true);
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

function quotaAccount(parent, account) {
  const icon = element("span", parent, null, "quota-kind " + account.kind);
  icon.title = account.kind;
  icon.setAttribute("role", "img");
  icon.setAttribute("aria-label", account.kind);
  icon.append($("#kind-" + account.kind).content.cloneNode(true));
  element("span", parent, account.name, "account-name");
}

function quotaBlock(parent, subscription, expanded) {
  parent.style.setProperty("--c", subscription.color || "#A9B6C6");
  const name = element("span", parent, null, "an");
  const mark = element("span", name, subscription.heading[0], "mark");
  mark.setAttribute("aria-hidden", "true");
  if (subscription.icon) {
    const image = element("img", mark);
    image.alt = "";
    image.onerror = () => { mark.textContent = subscription.heading[0]; };
    image.src = subscription.icon;
  }
  name.append(subscription.heading);
  const [first, ...others] = subscription.accounts;
  if (expanded) {
    const accounts = element("span", parent, null, "accs");
    for (const account of subscription.accounts) {
      const row = element("span", accounts);
      quotaAccount(element("span", row, null, "nm"), account);
      element("em", row, account.kind, account.kind);
    }
  } else {
    const preview = element("span", parent, null, "first");
    quotaAccount(preview, first);
    if (others.length) element("i", preview, "and " + others.length + " more");
  }
  if (subscription.blocked && (expanded || !subscription.windows.some(window => window.reset_at === subscription.blocked.reset_at))) {
    const blocked = subscription.blocked;
    const when = element("small", parent, null, "quota-when");
    element("span", when, blocked.out, blocked.role);
    when.append(blocked.until + " ");
    showQuotaCountdown(when, blocked.reset_at);
  }
  if (subscription.status) element("small", parent, subscription.status);
  if (subscription.reason) element("small", parent, subscription.reason);
  for (const fact of [...subscription.windows, subscription.paid].filter(Boolean)) {
    const style = fact.role === "low" ? " low" : fact.role === "empty" ? " out" : "";
    const line = element("span", parent, null, "lb" + style);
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

function limitsPanel() {
  title("Limits", "What is left on each subscription");
  const limits = element("div", details, null, "limits");
  element("small", limits, quotaStatus(), "quota-status");
  for (const subscription of quota?.subscriptions || []) quotaBlock(element("div", limits, null, "ab"), subscription, true);
}

let openQuota = null;
function toggleQuota(id) {
  const focus = id || openQuota;
  openQuota = openQuota === id ? null : id;
  drawLimits(view.querySelector(".limits-place"), 0);
  const button = find(focus);
  button?.focus({preventScroll:true});
  if (openQuota) button?.scrollIntoView({block:"nearest", inline:"nearest"});
}

document.addEventListener("click", event => {
  if (!folded && openQuota && !event.target.closest(".limit-cell")) toggleQuota(null);
}, true);

function drawLimits(place, accountsScroll = place.querySelector(".pop .accs")?.scrollTop ?? 0) {
  const top = main.scrollTop;
  const focused = place.contains(document.activeElement) && document.activeElement.dataset.id;
  const subscriptions = quota?.subscriptions;
  if (subscriptions && !subscriptions.some(item => "quota:" + item.key === openQuota)) openQuota = null;
  place.replaceChildren();
  place.hidden = subscriptions?.length === 0 && !quotaFailed;
  if (place.hidden) {
    if (focused) restoreFocus();
    return;
  }
  const fold = folding(place, "limits", "Limits", ...lowestLimit(subscriptions ?? []));
  const card = element("section", fold, null, "limits");
  const heading = element("h2", card);
  opener(heading, "limits", "Limits");
  element("span", fold === place ? heading : card, quotaStatus(), "quiet quota-status");
  const boxes = element("div", card, null, "lims");
  for (const subscription of subscriptions || []) {
    const cell = element("div", boxes, null, "limit-cell");
    const id = "quota:" + subscription.key;
    const closed = button(cell, id, null, () => toggleQuota(id), "ab");
    if (folded) {
      inPlace(closed, "limits", expanded => quotaBlock(closed, subscription, expanded));
      continue;
    }
    closed.setAttribute("aria-expanded", "false");
    quotaBlock(closed, subscription, false);
    if (openQuota === id) {
      delete closed.dataset.id;
      const opened = button(element("div", cell, null, "pop"), id, null, () => toggleQuota(id), "ab");
      opened.setAttribute("aria-expanded", "true");
      quotaBlock(opened, subscription, true);
      element("span", opened.querySelector(".an"), "Close", "quota-close");
      opened.querySelector(".accs").scrollTop = accountsScroll;
    }
  }
  if (focused) restoreFocus(find(focused));
  if (folded) main.scrollTop = top;
}

function runsOn(parent, accounts) {
  if (!accounts?.length) return;
  const own = element("small", parent, "runs on ", "window-account");
  for (const [index, account] of accounts.entries()) {
    if (index) own.append(" · ");
    const name = element("span", own);
    accountDot(name, account.color);
    name.append(account.name);
  }
}

function accountsAtWork(parent, groups, focused = false) {
  const workers = new Set(groups.flatMap(group => (group.workers || []).map(account => account.tool + ":" + account.name)));
  const section = element("section", folding(parent, "accounts", "Accounts at work", known ? workers.size || (focused && groups[0]?.own?.length) || "quiet" : "?", "muted"));
  element("h2", section, "Accounts at work");
  for (const group of groups) {
    const card = element("div", section, null, "at");
    const person = data.guardians.find(g => g.id === group.guardian);
    if (!focused) {
      element("b", card, person ? groupName(person) : group.guardian);
      if (!folded) runsOn(card, group.own);
    }
    if (focused || folded) for (const account of group.own || []) {
      const row = element("div", card, null, "at-own");
      const name = element("span", row);
      accountDot(name, account.color);
      name.append(account.name);
      element("span", row, "overseer", "pill guardian");
    }
    for (const account of group.workers || []) {
      const row = opener(card, "account:" + group.guardian + ":" + account.tool + ":" + account.name, null, undefined, "at-row");
      const name = element("span", row);
      accountDot(name, account.color);
      name.append(account.name);
      element("span", row, account.count);
    }
  }
  if (!known || !groups.length) element("small", section, known ? "No work" : "Not known");
  return section;
}

function allWork(accountsScroll) {
  view.className = "overview aw";
  element("h1", view, "All work");
  overviewNeedsWidget(view, null);
  workProblems();
  if (!data.letters || data.letters.length) inboxWidget(view);
  const limits = element("div", view, null, "limits-place");
  const {left, right} = columns();
  const now = nowSection(left, overview?.now);
  nowGroups(now, overview?.[by] || [], overview?.now?.compact || false);
  if (!known || !work.length) element("small", now, known ? "Nothing is running." : "Not known");
  if (by === "project" && !data.projects.length) element("small", now, "No projects yet. A project appears when a Guardian has read its whole context or works on it.");
  const accountSection = accountsAtWork(right, overview?.accounts || []);
  const groups = by === "project" ? [...data.projects, ...data.guardians] : [...data.guardians, ...data.projects];
  const quiet = groups.filter(group => quietIds.includes(groupId(group))).map(groupName);
  if (known && quiet.length) element("div", accountSection, "Quiet · " + quiet.join(", "), "rest");
  if (folded) view.append(limits);
  drawLimits(limits, accountsScroll);
}

function childNavigation(list, id, page, amount) {
  const target = page ? id + "/" + page : id;
  const node = button(list, page ? target : id + "/overview", null, () => choose(target), "split child-page");
  pageName(node, pageNames[page] || "Overview", amount ? [[amount, "muted", spokenCount(amount, countNouns[page])]] : []);
  if (folded) {
    const sign = {goals:"goal", documents:"file-text"};
    node.prepend($("#kind-" + (sign[page] || page || "overview")).content.cloneNode(true));
  }
  if (target === selection) node.setAttribute("aria-current", "page");
}

function workProblems() {
  for (const issue of data.problems) {
    const target = projectById(issue.id)?.name || (issue.id && guardian(issue.id));
    element("div", view, "! " + [target, issue.message, issue.fix].filter(Boolean).join(" · "), "low");
  }
}

let markedPage = "all", menuOpen = false, menuOwner, folded, firstShown;
const phoneBar = $("#phone-bar"), phoneControl = $("#phone-control");
const detailNames = {goal:"Goal", milestone:"Milestone", task:"Task", run:"Run", chat:"Story", need:"Needs you",
  "needs-you":"Needs you", older:"Needs you", inbox:"Inbox", letter:"Letter", limits:"Limits", account:"Account"};

function placePhoneBar(inPanel) {
  const parent = folded && inPanel ? panel : document.body;
  if (phoneBar.parentElement === parent) return;
  if (parent === panel) panel.prepend(phoneBar);
  else nav.before(phoneBar);
}

function drawPhoneBar() {
  document.body.classList.toggle("phone-menu-open", folded && menuOpen);
  main.inert = Boolean(folded && menuOpen);
  if (!folded || !data) return;
  const [id, page] = selection.split("/");
  const group = currentOwner(id);
  const address = addresses.at(-1);
  const kind = address?.id.split(":")[0];
  const title = kind === "milestone" ? "Milestone" : pageNames[page] || detailNames[kind] || (group ? "Overview" : "All work");
  phoneBar.dataset.mode = menuOpen ? "close" : address ? "back" : "menu";
  phoneControl.setAttribute("aria-label", menuOpen ? "Close menu" : address ? "Back" : "Open menu");
  if (address) phoneControl.removeAttribute("aria-expanded");
  else phoneControl.setAttribute("aria-expanded", String(menuOpen));
  $("#phone-title").textContent = menuOpen ? "Menu" : title;
  const owner = $("#phone-owner");
  owner.textContent = menuOpen ? "" : address?.letter ? "" : group?.name || "";
  owner.classList.toggle("guardian", Boolean(!address?.letter && group && !group.path));
  if (address?.letter) letterHeading(owner, address.letter);
  const current = page ? nav.querySelector("[aria-current]") : find(id);
  const counts = menuOpen || address || !current || page === "history" ? [] : [...current.childNodes].filter(node => node.className === (page ? "muted" : "owner"));
  $("#phone-counts").replaceChildren(...counts.map(node => node.cloneNode(true)));
}

phoneControl.onclick = () => {
  if (addresses.length) return backPanel();
  if (!data) return;
  menuOpen = !menuOpen;
  menuOwner = menuOpen ? selection.split("/")[0] : null;
  drawNavigation();
  drawPhoneBar();
  if (menuOpen) {
    nav.scrollTop = 0;
    nav.querySelector("[aria-current]")?.scrollIntoView({block:"nearest", inline:"nearest"});
  }
};

function drawNavigation() {
  const groupKey = selection.split("/")[0];
  const offset = nav.scrollTop;
  nav.replaceChildren();
  element("h1", nav, "Legion");
  navigation(nav, null);
  for (const [heading, groups] of [["Projects", data.projects], ["Guardians", data.guardians]]) {
    element("h2", nav, heading);
    for (const group of groups) {
      const id = groupId(group);
      const list = folded ? element("div", nav, null, "menu-group") : nav;
      navigation(list, group);
      if (id !== (folded && menuOpen ? menuOwner : groupKey)) continue;
      const children = folded ? element("div", list, null, "menu-pages") : list;
      if (folded) childNavigation(children, id, "");
      if (group.path) {
        const view = data.project?.id === group.id ? projectView : null;
        if (!folded && !view) continue;
        for (const [name, amount] of [["goals", view?.goals_page.badge?.text], ["backlog", view?.backlog.badge?.text],
          ["documents"], ["artifacts", id === groupKey ? artifacts?.count : null], ["history", view ? historyPage?.badge?.text : null]]) {
          childNavigation(children, id, name, amount);
        }
      } else if (folded || id === artifacts?.owner) childNavigation(children, id, "artifacts", id === artifacts?.owner ? artifacts.count : null);
    }
  }
  if (folded) nav.append(signed);
  else if (signed.parentElement !== main) main.prepend(signed);
  nav.scrollTop = offset;
}

const closedContent = "details:not([open]) > :not(summary), details:not([open]) > :not(summary) *";
const pageFocus = () => find(folded ? "menu" : selection) || nav.querySelector("[aria-current]");

function restoreFocus(node) {
  if (node?.hidden === true || node?.closest(".pack-row")?.hidden === true) node = packSearch;
  if (folded && !menuOpen && node?.closest("nav")) node = phoneControl;
  if (!node || node.closest(closedContent)) node = pageFocus();
  node?.focus({preventScroll:true});
}

function draw(keepInlinePosition = false) {
  let focus = document.activeElement.dataset.id;
  const top = main.scrollTop;
  const bounds = keepInlinePosition && folded && main.getBoundingClientRect();
  const anchor = bounds && [...view.querySelectorAll("button[aria-expanded]")].find(node => {
    const y = node.getBoundingClientRect().top;
    return y >= bounds.top && y < bounds.bottom && !node.closest(closedContent);
  });
  const anchorTop = anchor && anchor.getBoundingClientRect().top;
  const beforeLarge = scrollBeforeLarge;
  const previousPreview = view.querySelector(".list-preview");
  const previousFilters = folded ? view.querySelector(".list-filters") : null;
  const filterScroll = previousFilters?.scrollLeft ?? 0;
  const previousFilter = previousFilters?.querySelector('[aria-pressed="true"]')?.dataset.id;
  const accountsScroll = view.querySelector(".limits-place")?.querySelector(".pop .accs")?.scrollTop ?? 0;
  const fileLayout = previousPreview && activeFile?.scroller === previousPreview ? previousPreview.parentElement : null;
  previewScroll = previousPreview?.scrollTop ?? previewScroll;
  if (folded !== narrow()) {
    menuOpen = false;
    clearInlineSpace();
  }
  folded = narrow();
  inlinePlace = null;
  firstShown = false;
  const [groupKey, page] = selection.split("/");
  const group = currentOwner(groupKey);
  if (!group && selection !== "all") {
    closePanel();
    selection = "all";
    focus = selection;
    setNotice("That selection is no longer available. Showing All work.");
  }
  remember();
  drawNavigation();
  const current = nav.querySelector("[aria-current]") || find(groupKey) || find("all");
  for (const child of [...view.children]) if (child !== packSearch && child !== rangeEditor && child !== fileLayout) view.removeChild(child);
  if (page !== "history" || listFilter !== "custom") rangeEditor.hidden = true;
  packSearch.hidden = !group || !(page === "documents" ? documentsPage : page === "artifacts" && artifacts?.owner === groupKey.replace(/^project:/, ""));
  packSearch.placeholder = page === "documents" ? "Find by name" : "Find by name or #tag";
  view.className = "";
  packEmpty = null;
  packRows = [];
  if (group && page) {
    workProblems();
    pageView(group, page);
  } else if (group) focusView(group);
  else allWork(accountsScroll);
  const filters = folded && view.querySelector(".list-filters");
  if (filters) {
    filters.scrollLeft = filterScroll;
    const selected = find("filter:" + listFilter);
    if (selected && previousFilter !== selected.dataset.id) {
      const offset = selected.offsetLeft - filters.scrollLeft;
      if (offset < 16) filters.scrollLeft += offset - 16;
      else filters.scrollLeft += Math.max(0, offset + selected.offsetWidth + 16 - filters.clientWidth);
    }
  }
  if (!drawPanel(previousPreview)) focus = selection;
  if (focus && !dateInputs.includes(document.activeElement) && (focus !== "pack-search" || packSearch.hidden)) {
    let node = find(focus === "pack-search" ? selection : focus);
    if (!node || node.disabled) {
      if (focus.startsWith("answer:")) node = find("need:" + focus.slice("answer:".length).split("/")[0]);
      if (focus.startsWith("detail:answer:")) node = folded && !panel.open ? find("need:" + focus.slice("detail:answer:".length).split("/")[0]) : $("#close");
    }
    if (!node && focus.startsWith("milestone:")) node = find(focus.split(":task:")[0]);
    restoreFocus(node);
  }
  main.scrollTop = beforeLarge && !scrollBeforeLarge ? beforeLarge.main : top;
  const sameRow = anchor && find(anchor.dataset.id);
  if (sameRow && !sameRow.closest(closedContent)) keepInlineTitle(sameRow, anchorTop);
  if (!folded && current && current.dataset.id !== markedPage) {
    markedPage = current.dataset.id;
    current.scrollIntoView({block:"nearest", inline:"nearest"});
  }
}

async function request(path, bearer, options = {}) {
  const opening = attempt;
  const headers = {Authorization:"Bearer " + bearer, ...(options.body && {"Content-Type":"application/json"})};
  const reply = await fetch(path, {headers, mode:"same-origin", credentials:"omit", redirect:"error", signal:AbortSignal.timeout(15000), ...options});
  if (outside && opening === attempt) {
    if (reply.status === 401) endSignIn(wrongToken);
    // A failed answer reads again to resolve its result and check the token store.
    if (path !== "/dashboard/answer" && reply.status === 503 && reply.headers.get("Legion-Token-Store") === "unavailable") endSignIn(unreadableTokens, true);
  }
  return reply;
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
        if (addresses[0]?.id === "limits") drawPanel();
      }
    }
    if (key && !document.hidden) quotaTimer = setTimeout(readLimits, attempt === opening ? Math.min(delay, 30000) : 0);
  }
}

function readPlace() {
  return addresses.findLast(item => item.place)?.place || inlinePlace || (selection && selection !== "all" ? selection.replace(/^project:/, "") : "");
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

let pageNotice = "";
function setNotice(message = pageNotice) {
  pageNotice = message;
  const text = [pageNotice, answerNotice?.text].filter(Boolean).join(" ");
  if ($("#notice").textContent !== text) $("#notice").textContent = text;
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
    if (reply.status === 403 && !outside) {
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
    if (!current() || sendingAnswers.size) return;
    setStatus("");
    canAnswer = !outside || answer.token?.right === "read and answer";
    if (answerNotice) {
      const {need, postStopped, refused} = answerNotice;
      const latest = answer.data.needs.find(question => question.id === need.id);
      if (!canAnswer || latest?.confirmed !== need.confirmed || (answer.display.answers?.[need.id] && !refused) || (postStopped && answer.display.answers)) {
        answerNotice = null;
        setNotice();
      }
    }
    if (outside) {
      emptyForm();
      signin.hidden = true;
      signed.hidden = false;
      signedName.textContent = answer.token.name;
    }
    for (const diagram of document.querySelectorAll(".diagram")) diagram.retryDiagram?.();
    const snapshot = JSON.stringify({...answer.data, read_at:answer.data.read_at.slice(0, 16), display:answer.display, canAnswer});
    if (previous === snapshot && !pinFocus) {
      if (activeFile?.retry) drawPanel();
      return;
    }
    data = answer.data;
    redrawChangedAnswers(data.needs);
    ({known, work:display = {}, project:projectView, history:historyPage, artifacts, documents:documentsPage, roles, guardian_repairs:guardianRepairs, quiet:quietIds = [], answers:sentAnswers, overview} = answer.display);
    work = (data.runs || []).map(run => ({...run, uid:"run:" + run.id, projects:run.project ? [run.project] : []}));
    for (const g of data.guardians) {
      for (const chat of g.conversations) if (chat.window) work.push({...chat, uid:"chat:" + chat.session + ":" + chat.id, guardian:g.id});
    }
    workById = new Map(work.map(item => [item.uid, item]));
    const scrollToPin = pinFocus && document.activeElement.dataset.id === pinFocus;
    draw(true);
    if (returningTo) {
      main.scrollTop = returningTo.main;
      if (panel.open) panel.scrollTop = returningTo.detail ?? 0;
      restoreFocus(find(returningTo.focus));
      returningTo = undefined;
    }
    if (scrollToPin) find(pinFocus)?.scrollIntoView({block:"nearest"});
    pinFocus = null;
    previous = snapshot;
  } catch {
    if (current()) {
      // A lost connection is not a sign-out. Before the first view, the sign-in comes back and the token stays.
      if (outside && signed.hidden) endSignIn("Read failed. Try again.", true);
      else setStatus("Read failed. " + stale + " " + silent);
    }
  } finally {
    reading = false;
    const pause = Math.max(2000, 10 * Math.min(serviceMs, performance.now() - started));
    if (key && !document.hidden) timer = setTimeout(read, changed ? 0 : (retry ?? pause));
  }
}

function followDetail(place) {
  const target = place?.match(/^([^/]+)\/(goals|backlog|history|documents|artifacts)\/([\s\S]+)$/);
  if (!target) return;
  const [, owner, page, path] = target, shelf = owner + "/" + page;
  if (page === "artifacts") {
    const slash = path.indexOf("/"), group = slash < 0 ? path : path.slice(0, slash), file = slash < 0 ? "" : path.slice(slash + 1);
    if (file.includes("/")) return;
    selection = (owner.startsWith("guardian:") ? "" : "project:") + shelf;
    const id = "pack:" + shelf + "/" + group;
    addresses.push({id, source:id});
    if (file) addresses.push({id:"file:" + place, source:"detail:file:" + place});
  } else if (page === "documents") {
    const names = path.split("/");
    if (owner.startsWith("guardian:") || names.some(name => !name || name === "." || name === "..")) return;
    selection = "project:" + shelf;
    const id = `document:${names.length > 1 ? "folder" : "file-text"}:${names[0]}`;
    addresses.push({id, source:id}, {id:"file:" + place, source:"detail:file:" + place});
  } else {
    if (page === "goals" && !/^(goal|milestone|task):/.test(path)) return;
    selection = "project:" + shelf;
    const id = page === "history" ? "history:" : page === "backlog" && !path.startsWith("backlog:") ? "backlog:" + path : path;
    addresses.push({id, place:page === "backlog" ? shelf + "/" + id.slice("backlog:".length) : place, source:page === "history" ? "" : id});
  }
}

async function openView() {
  const opening = new URLSearchParams(outside ? "" : location.hash.slice(1));
  history.replaceState(history.state, "", location.pathname);
  const code = opening.get("code"), current = ++attempt;
  key = null;
  listFilter = "all";
  rangeEditor.hidden = true;
  returningTo = undefined;
  inlinePlace = null;
  clearInlineSpace();
  packSearch.value = "";
  quota = null;
  openQuota = null;
  quotaDue = 0;
  quotaFailed = false;
  closePanel();
  setNotice("");
  setStatus(outside ? "" : reopen);
  const asked = opening.has("code");
  // A new opening replaces what the tab kept, also when its code is refused.
  if (asked) forget();
  let tab = asked ? null : recall();
  if (asked) {
    try {
      const reply = await request("/dashboard/key", code, {method:"POST", referrerPolicy:"same-origin"});
      if (!reply.ok) return;
      const grant = await reply.json();
      if (current !== attempt) return;
      tab = {key:grant.key, by:opening.get("by") === "guardian" ? "guardian" : "project", selection:opening.has("project") ? "project:" + opening.get("project") : "all"};
    } catch {
      return;
    }
  }
  if (!tab) {
    if (outside) showSignIn();
    return;
  }
  ({key, by, selection} = tab);
  followDetail(opening.get("place") || tab.place);
  if (!opening.has("place") && addresses[1]) addresses[1].restored = true;
  if (!opening.has("place") && tab.row && tab.row !== addresses[0]?.id) {
    addresses[0] = {id:tab.row, place:addresses[0]?.place, source:tab.row};
  }
  listFilter = tab.listFilter || (selection.endsWith("/history") ? "week" : "all");
  rangeDates = tab.rangeDates || [];
  previous = null;
  remember();
  setStatus("Loading…");
  navigate();
  readLimits();
}

document.addEventListener("visibilitychange", read);
document.addEventListener("visibilitychange", readLimits);
history.scrollRestoration = "manual";
window.addEventListener("popstate", () => {
  if (location.hash) return; // The opening link is handled by hashchange.
  if (!discardingDetailStep && !history.state?.dashboardDetail && addresses.length) backPanel();
  discardingDetailStep = false;
  syncDetailHistory();
});
window.addEventListener("hashchange", openView);
openView();
