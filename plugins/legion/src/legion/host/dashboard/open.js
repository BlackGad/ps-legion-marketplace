// Open items, folds, the side panel and focus.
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
  if (!folded) menuOwner = undefined;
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

function title(label, text) {
  addresses.at(-1).title = text;
  element("h2", details, label);
  element("h3", details, text).id = "title";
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

const closedContent = "details:not([open]) > :not(summary), details:not([open]) > :not(summary) *";
const pageFocus = () => find(folded ? "menu" : selection) || nav.querySelector("[aria-current]");

function restoreFocus(node) {
  if (node?.hidden === true || node?.closest(".pack-row")?.hidden === true) node = packSearch;
  if (folded && !menuOpen && node?.closest("nav")) node = phoneControl;
  if (!node || node.closest(closedContent)) node = pageFocus();
  node?.focus({preventScroll:true});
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
