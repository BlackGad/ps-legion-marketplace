// List pages and details for goals, backlog and history.
const itemPacks = id => projectView?.packs_by_item?.[id] || [];
const taskPacks = task => itemPacks(task.milestoneId + "/" + task.id);

function packCount(parent, packs) {
  if (packs?.length) element("div", parent, count(packs.length, "artifact"), "muted");
}

function packLinks(packs = [], parent = details) {
  if (!packs.length) return;
  const panel = parent === details;
  element("h4", parent, "Artifacts", panel ? "muted" : "label");
  const links = panel ? parent : element("div", parent, null, "packs");
  for (const {title, address, file_count} of packs) {
    const id = "pack:" + address;
    const open = () => choose("project:" + address.slice(0, address.lastIndexOf("/")), {id, source:id});
    const link = button(links, "work-pack:" + address, null, open, "work-detail goal-pack");
    link.append($("#kind-folder").content.cloneNode(true));
    if (!panel) link.append($("#kind-artifacts").content.cloneNode(true));
    element("span", link, title);
    if (file_count != null) element("small", link, file_count, "muted");
    if (!panel) element("i", link, "›").setAttribute("aria-hidden", "true");
  }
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

function historyPreview(preview, row) {
  const openedFile = historyPage?.opened;
  const loaded = openedFile && openedFile.address === row.place;
  element("p", preview, row.meta, "muted");
  const lines = loaded ? openedFile.lines || [] : [];
  for (const line of [...(row.fallback || []), ...lines]) {
    if (line.kind) partRow(preview, row.mark === "goal", line);
    else if (line.parts) formattedText(line.role === "owner" ? element("div", preview, null, "list-quote") : preview, line);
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
    }, "it" + (wrap ? " pack-open" : name === "goals" ? " goal-state " + row.mark + (row.value === "Waiting" ? " waits" : "") : row.value === "removed" ? " off" : ""));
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
    if (row.tally || row.date) element("small", state, row.tally || row.date, history ? "history-time" : "");
    if (row.artifacts) element("small", state, row.artifacts, "backlog-artifacts");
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

function detailBox(parent, id, title, preview = element("aside", parent, null, "list-preview")) {
  preview.dataset.row = id;
  preview.setAttribute("aria-label", title);
  const actions = element("div", preview, null, "list-actions");
  button(actions, "close-preview", "×", () => closePanel(), "list-close").setAttribute("aria-label", "Close preview");
  const heading = element("h2", preview, title);
  return {preview, heading};
}

function drawListPreview(page, render, previousPreview = view.querySelector(".list-preview"), resolve = listOpening) {
  const address = addresses[0], list = view.querySelector(".list-view");
  if (list && !folded && render === fileListPreview) {
    if (selection.endsWith("/documents")) documentSummaries(list);
    else placeArtifactTags();
  }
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
  const title = (folded && opened?.title) || row?.title || opened.title;
  if (row?.id === address.id) address.title = title;
  const {preview, heading} = detailBox(list, address.id, title, body ? old : undefined);
  if (style) preview.classList.add(style);
  if (opened) render(preview, opened, address.id, heading);
  else element("p", preview, "Loading…", "muted");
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

function partRow(parent, goal, {kind, title, state = "", notes = [], rail, tone, id, extra, waiting_note}, closed = false, toggle, expanded) {
  const inset = goal && kind !== "milestone" && kind !== "note" && title !== "Milestones";
  const classes = "goal-part " + kind + (inset ? " inset" : "") + (rail ? " rail-" + rail : "") + " " + (tone || state.split(" ")[0])
    + (extra ? " extra" : "") + (closed ? " closed-part" : "");
  const row = toggle ? button(parent, "goal-preview:" + id, null, toggle, classes) : element("div", parent, null, classes);
  if (toggle) row.setAttribute("aria-expanded", String(expanded));
  if (id) row.dataset.id = "goal-preview:" + id;
  if (kind === "heading" || kind === "note") {
    element(kind === "note" ? "p" : inset || !folded && title !== "Milestones" ? "h5" : "h4", row, title, kind === "note" ? "muted" : "");
    return;
  }
  element("i", row).setAttribute("aria-hidden", "true");
  const text = element("span", row, title);
  notes.forEach((note, index) => element("em", text, note, index === waiting_note ? "waiting-note" : ""));
  element("small", row, state);
}

function goalParts(preview, lines, id) {
  const milestones = new Map();
  let section;
  for (const line of lines) {
    if (line.kind === "milestone") {
      section = {line, parts:[]};
      milestones.set(line.id, section);
    } else if (line.kind === "note") section = undefined;
    else section?.parts.push(line);
  }
  const choices = [...milestones.values()].filter(({parts}) => parts.length).map(({line}) => line);
  const address = addresses[0];
  if (address.goalMilestone !== "" && !choices.some(line => line.id === address.goalMilestone)) {
    const target = id.startsWith("task:") ? "milestone:" + id.slice(5, id.lastIndexOf("/")) : id;
    address.goalMilestone = choices.find(line => line.id === target)?.id
      || choices.find(line => line.tone === "active" || line.tone === "waiting")?.id;
  }
  let closed = false;
  for (const line of lines) {
    if (line.kind === "milestone") {
      const expanded = address.goalMilestone === line.id;
      const toggle = milestones.get(line.id).parts.length ? () => {
        const source = "goal-preview:" + line.id;
        const top = find(source).getBoundingClientRect().top;
        address.goalMilestone = expanded ? "" : line.id;
        drawPanel();
        const row = find(source);
        const panel = view.querySelector(".list-preview");
        panel.scrollTop += row.getBoundingClientRect().top - top;
        row.focus({preventScroll:true});
      } : undefined;
      partRow(preview, true, line, false, toggle, expanded);
      closed = !expanded;
    } else partRow(preview, true, line, closed && line.kind !== "note");
  }
}

function goalsPreview(preview, opened, id) {
  element("p", preview, opened.kind + " · " + opened.status, "muted");
  if (opened.description) element("p", preview, opened.description);
  for (const [label, text] of [["Why it is paused", opened.pause], ["Waiting for", opened.waiting]]) {
    if (!text) continue;
    element("h4", preview, label);
    element("p", preview, text);
  }
  if (opened.kind === "Goal" && !folded) goalParts(preview, opened.lines, id);
  else for (const line of opened.lines) partRow(preview, opened.kind === "Goal", line);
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
  pageTitle(group, page);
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
