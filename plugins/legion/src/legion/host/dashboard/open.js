// Open items, folds and focus.
const narrow = () => document.body.clientWidth <= 700;
const inlineItems = new Map();
let inlinePlace, inlineScroll;

function clearInlineSpace() {
  view.style.removeProperty("--inline-before");
  view.style.removeProperty("--inline-after");
  inlineScroll = undefined;
}

main.onscroll = () => {
  if (addresses[0]?.letter || inlineScroll === undefined || main.scrollTop === inlineScroll) return;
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
    inlineItems.set(key, open ? null : id);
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

function detailOrigin(focus) {
  return {selection, listFilter, rangeDates, addresses:[...addresses], search:packSearch.value,
    main:main.scrollTop, detail:view.querySelector(".list-preview")?.scrollTop, focus};
}

function choose(id, detail = null) {
  menuOpen = false;
  if (!folded) menuOwner = undefined;
  returningTo = undefined;
  clearInlineSpace();
  // Back returns to the place a detail was opened from.
  if (detail && (addresses.length || id !== selection)) {
    detail.from = detailOrigin(document.activeElement.dataset.id);
  }
  if (addresses.length) closeDetail(false);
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
  const before = readPlace();
  setNotice("");
  addresses.length = 0;
  if (address.letter) address.from = detailOrigin(address.source);
  addresses.push(address);
  if (address.letter) {
    main.scrollTop = 0;
    draw();
    phoneControl.focus({preventScroll:true});
  } else drawDetail();
  if (readPlace() !== before) navigate();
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

function closeDetail(refresh = true, returnFocus = true) {
  const before = readPlace();
  setLarge(false);
  const focus = find(addresses[0]?.source);
  releaseFileCopy(activeFile);
  activeFile = null;
  addresses.length = 0;
  previewScroll = 0;
  const pane = view.querySelector(".list-preview");
  if (pane) pane.parentElement.removeChild(pane);
  view.querySelector('.list-rows [aria-expanded="true"]')?.setAttribute("aria-expanded", "false");
  view.querySelector(".letter-page")?.remove();
  filterPacks();
  drawPhoneBar();
  if (returnFocus) restoreFocus(focus);
  remember();
  // A page change can close one detail and open another in the same turn.
  queueMicrotask(syncDetailHistory);
  if (refresh && readPlace() !== before) navigate();
}

function backDetail() {
  // A phone closes an open file first. A computer shows it beside its detail, so one Back leaves both.
  const fromPage = (addresses.length === 1 || !folded) && addresses[0]?.from;
  if (fromPage) {
    const {letter} = addresses[0];
    closeDetail(false, false);
    ({selection, listFilter, rangeDates} = fromPage);
    packSearch.value = fromPage.search;
    addresses.push(...fromPage.addresses);
    previewScroll = fromPage.detail ?? 0;
    if (!letter) {
      returningTo = fromPage;
      previous = null;
    }
    draw();
    main.scrollTop = fromPage.main;
    restoreFocus(find(fromPage.focus));
    if (!letter) navigate();
    return;
  }
  if (addresses.length < 2 || !folded) return closeDetail();
  const before = readPlace(), from = addresses.pop();
  drawDetail();
  const preview = view.querySelector(".list-preview");
  if (preview && addresses[0].scroll != null) preview.scrollTop = addresses[0].scroll;
  remember();
  find(from.source)?.focus({preventScroll:true});
  if (readPlace() !== before) navigate();
}

function missingItemNotice(address) {
  const kind = address.id.split(":")[0];
  const names = {backlog:"backlog item", goal:"goal", milestone:"milestone", task:"task", file:"file"};
  const name = address.title ? '"' + address.title + '"' : "This " + (names[kind] || "item");
  if (kind === "backlog") return name + " is no longer in the Backlog. Look for it in Goals or History.";
  if (["goal", "milestone", "task"].includes(kind)) return name + " is no longer in Goals. Look for it in History.";
  return name + " is no longer shown.";
}

function drawDetail(previousPreview) {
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

function setStatus(text) {
  if ($("#status").textContent !== text) $("#status").textContent = text;
}

let pageNotice = "";
function setNotice(message = pageNotice) {
  pageNotice = message;
  const text = [pageNotice, answerNotice?.text].filter(Boolean).join(" ");
  if ($("#notice").textContent !== text) $("#notice").textContent = text;
}
