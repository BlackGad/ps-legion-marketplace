// Page list, its width and the phone bar.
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
