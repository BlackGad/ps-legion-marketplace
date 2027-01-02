// File previews, open files and Large view.
function fileListPreview(preview, row, id, heading) {
  preview.classList.add("file-preview");
  preview.onkeydown = null;
  const documents = id.startsWith("document:"), single = !folded && id.startsWith("document:file-text:");
  const letter = id.startsWith("letter:");
  const files = row.files || [], state = addresses[0];
  const chosen = addresses[1];
  let file = files.find(file => "file:" + file.address === chosen?.id);
  if (!single && chosen?.restored && file?.kind === "page") {
    addresses.length = 1;
    file = undefined;
    remember();
  } else if (chosen && !file) {
    addresses.length = 1;
    remember();
    setNotice(missingItemNotice(chosen));
  }
  if (single && !chosen && files.length) {
    file = files[0];
    const id = "file:" + file.address;
    addresses.push({id, source:"detail:" + id, title:file.name});
    remember();
  }
  const nested = documents || files.some(file => file.name.includes("/"));
  const tree = !folded && nested && !single ? folderRows(files.map(file => file.name)) : null;
  const words = tree ? searchWords() : [];
  // A document's path starts with its top folder; an artifact's title is no part of a path.
  const root = documents ? row.title + "/" : "";
  if (tree) file = prepareFolders(tree, words, root, state, file);
  preview.classList.toggle("single-file", single && !!file);
  if (!file) {
    setLarge(false);
    releaseFileCopy(activeFile);
    activeFile?.body.remove();
    activeFile = null;
  }
  if (single && file) {
    fileLargeButton(preview.querySelector(".list-actions"));
    showFile(file, preview);
    return;
  }
  const facts = letter ? [row.subtitle, row.received || row.date] : [row.value, row.date];
  const meta = element("p", preview, facts.filter(Boolean).join(" · "), "muted");
  if (row.usedBy?.length) element("span", meta, " · Used by ");
  row.usedBy?.forEach((user, index) => {
    if (index) element("span", meta, " ");
    const parts = user.place.split("/"), shelf = parts.slice(0, 2).join("/");
    const id = parts[1] === "history" ? "history:" : parts[1] === "backlog" ? "backlog:" + parts[2] : parts.slice(2).join("/");
    // A long name wraps as one block, so its comma stands inside it.
    const name = index < row.usedBy.length - 1 ? user.title + "," : user.title;
    button(meta, "artifact-user:" + user.place, name, () => choose("project:" + shelf, {id, place:user.place, source:id}), "artifact-user");
  });
  if (letter) {
    if (row.problem) {
      element("p", preview, row.problem, "muted").setAttribute("role", "status");
      button(preview, "retry-letter", "Try again", () => {
        delete state.reading;
        drawDetail();
      }, "overview-link");
    } else {
      const text = row.text || "";
      const first = text.split("\n", 1)[0];
      const body = first === row.title ? text.slice(first.length).replace(/^[\r\n]+/, "") : text;
      if (body) paragraphs(element("div", preview, null, "letter-text"), body);
      if (files.length) element("p", preview, count(files.length, "file"), "files-line");
    }
  } else if (row.subtitle && (folded || !documents)) element("p", preview, row.subtitle);
  fileRows(files, preview, file, row.title, tree, words, root);
  if (folded && file) {
    heading.textContent = file.name;
    showFile(file, preview);
  }
  if (letter && !(folded && file)) letterActions(preview, state, row);
  if (!folded) measureFileHeading(preview, heading);
}

const letterConfirmationPause = 1100;

function letterActions(preview, state, row) {
  const box = element("div", preview, null, "letter-acts");
  if (state.letterQuestion?.revision !== row.revision) state.letterQuestion = null;
  if (state.letterRevision !== row.revision && state.letterResult) {
    if (!state.letterResult.revision) state.letterResult.revision = row.revision;
    else if (state.letterResult.revision !== row.revision) state.letterResult = null;
  }
  state.letterRevision = row.revision;
  const busy = Boolean(state.saving || state.changing);
  const pointerPress = event => event?.pointerType || event?.detail;
  const control = (parent, id, label, run, cls, confirm = false) => {
    const question = state.letterQuestion;
    const node = button(parent, id, label, event => {
      if (state.saving || state.changing) return;
      if (confirm ? Math.min(performance.now(), event.timeStamp) < question.readyAt : event.detail > 1) return;
      run(event);
    }, cls);
    node.disabled = busy;
    // Leave the choice focusable so that it keeps focus when it becomes available.
    if (confirm && performance.now() < question.readyAt) node.setAttribute("aria-disabled", "true");
    return node;
  };
  const line = (id, icon, label, note, run, cls = "") => {
    const node = control(box, id, null, run, "save-row " + cls);
    node.append($("#kind-" + icon).content.cloneNode(true));
    const words = element("span", node);
    element("b", words, label);
    if (note) element("small", words, note);
    return node;
  };
  if (state.letterResult) {
    const {text, refused} = state.letterResult;
    element("p", box, text, "act-result" + (refused ? " refused" : "")).setAttribute("role", "status");
  }
  const keep = row.keep;
  if (keep && (canAnswer || keep.saved)) {
    const node = line("keep:" + state.id, "artifacts", keep.saved ? "Open the artifact" : "Save as artifact",
      keep.saved ? "Saved " + keep.where + "." : "Stays " + keep.where + " when this letter goes away.", () => {
        if (!keep.saved) return saveLetter(state);
        const shelf = keep.address.slice(0, keep.address.lastIndexOf("/"));
        const id = "pack:" + keep.address;
        choose((shelf.startsWith("guardian:") ? "" : "project:") + shelf, {id, source:id});
      }, keep.saved ? "kept" : "");
    if (keep.saved) element("span", node, "›", "save-go").setAttribute("aria-hidden", "true");
  }
  if (!canAnswer) {
    state.letterQuestion = null;
    element("p", box, "This token may only read. To allow more, open Authorization in Legion and switch answer on.", "letter-foot");
    return;
  }
  if (!row.revision) return;
  const ask = (kind, focus, event) => {
    const question = kind && {kind, revision:row.revision, readyAt:performance.now() + letterConfirmationPause};
    state.letterQuestion = question;
    if (question) setTimeout(() => {
      if (addresses[0] !== state || state.letterQuestion !== question) return;
      for (const node of view.querySelectorAll(".letter-acts button[aria-disabled=true]")) node.removeAttribute("aria-disabled");
    }, letterConfirmationPause);
    drawDetail();
    const node = find(focus);
    // A keyboard user needs to see the newly focused choice.
    if (!pointerPress(event)) node?.scrollIntoView({block:"nearest"});
    restoreFocus(node);
  };
  if (state.letterQuestion) preview.onkeydown = event => {
    if (event.key !== "Escape" || event.defaultPrevented || event.repeat || scrollBeforeLarge) return;
    event.preventDefault();
    event.stopPropagation();
    ask(null, "letter-" + state.letterQuestion.kind);
  };
  const send = (action, guardian) => changeDashboardLetter(state, {id:state.id.slice("letter:".length), revision:row.revision, action, guardian});
  const group = (label, cls = "") => {
    const node = element("div", box, null, "act-ask " + cls);
    node.setAttribute("role", "group");
    node.setAttribute("aria-label", label);
    return node;
  };
  const guardians = data.guardians.filter(guardian => guardian.id !== row.guardian && !guardianRepairs?.ids?.includes(guardian.id));
  if (row.state !== "done" && guardians.length) {
    const open = state.letterQuestion?.kind === "give";
    const give = line("letter-give", "give", "Give it to a Guardian", row.takenBy ? row.takenBy + " has it in work now." : "Choose who gets it.",
      event => open ? ask(null, "letter-give", event) : ask("give", "letter-give:" + guardians[0].id, event), "quiet act-give");
    give.setAttribute("aria-expanded", String(open));
    if (open) {
      const list = group("Give it to a Guardian");
      for (const guardian of guardians) control(list, "letter-give:" + guardian.id, guardian.name, () => send("give", guardian.id), "who", true);
    }
  }
  if (row.state === "taken") line("letter-put-back", "putback", "Put it back", "It waits again until someone takes it.", () => send("put_back"), "quiet act-back");
  if (state.letterQuestion?.kind !== "delete") {
    line("letter-delete", "delete", "Delete this letter", "", event => ask("delete", "letter-keep-it", event), "quiet act-delete");
    return;
  }
  const question = group("Delete?", "danger-ask");
  element("b", question, "Delete this letter?");
  if (row.takenBy) element("p", question, row.takenBy + " has this letter in work. Deleting it does not stop " + row.takenBy + ".");
  const files = row.files?.length || 0;
  element("p", question, (files ? (files === 1 ? "Its file goes" : "Its " + files + " files go") + " too. " : "") +
    (keep?.saved ? "The artifact stays. " : "") + "This cannot be undone.");
  const choices = element("div", question, null, "choices");
  control(choices, "letter-delete-final", "Delete", () => send("delete"), "final", true);
  control(choices, "letter-keep-it", "Keep it", event => ask(null, "letter-delete", event), "keep");
}

const fileReadProblem = "{fileReadProblem}";
let closeFileClick;

function documentSummaries(list) {
  list.dataset.documents = "";
  for (const [row, node] of packRows) {
    if (!row.inside && row.sizeText == null) continue;
    node.querySelector("span > small").textContent = row.inside?.join(", ") ?? "Document";
    node.querySelector(".stt > span").textContent = row.sizeText ?? row.value;
    node.querySelector(".stt > small")?.remove();
    if (row.sizeText != null) {
      const file = row.files[0], icon = wideFileIcon(file), sign = node.querySelector(".file-kind");
      if (sign && !sign.classList.contains(icon)) sign.replaceWith($("#kind-file-" + icon).content.cloneNode(true));
    }
  }
}

function placeArtifactTags() {
  const filters = view.querySelector(".list-filters"), tags = view.querySelector(".pack-tags");
  if (!filters || !tags || tags.parentElement === filters) return;
  filters.dataset.artifactFilters = "";
  filters.append(tags);
}

const parentFolder = path => path.slice(0, path.lastIndexOf("/") + 1);

function matchesDocumentPath(words, path) {
  if (!words.length) return false;
  const name = searchForm(path);
  return words.every(word => name.includes(word));
}

function wideFileIcon(file) {
  const source = /\.(?:py|pyw|js|mjs|cjs|jsx|ts|tsx|css|sh|ps1|rb|go|rs|c|h|cpp|java|cs|sql)$/i;
  return source.test(file.name) ? "html" : file.icon;
}

function folderRows(names) {
  const root = new Map();
  for (const path of names) {
    let parent = "", siblings = root;
    const parts = path.split("/");
    for (const [depth, name] of parts.entries()) {
      if (depth === parts.length - 1) {
        siblings.set(name, {name, path, parent, depth});
        break;
      }
      const folder = parent + name + "/";
      if (!siblings.has(name + "/")) siblings.set(name + "/", {name, path:folder, parent, depth, count:0, children:new Map()});
      const entry = siblings.get(name + "/");
      entry.count++;
      siblings = entry.children;
      parent = folder;
    }
  }
  const rows = [], alphabetic = new Intl.Collator("en", {sensitivity:"base"});
  function flatten(entries) {
    const sorted = [...entries.values()].sort((a, b) => Number(!!b.children) - Number(!!a.children) || alphabetic.compare(a.name, b.name) || a.name.localeCompare(b.name, "en"));
    for (const {children, ...entry} of sorted) {
      rows.push(entry);
      if (children) flatten(children);
    }
  }
  flatten(root);
  return rows;
}

function prepareFolders(tree, words, root, state, file) {
  const path = file ? parentFolder(file.name) : "";
  let folder = state.openFolder || "";
  if (file && !folder.startsWith(path)) folder = path;
  const query = words.join(" ");
  if (state.fileQuery !== query) {
    state.fileQuery = query;
    const match = query && tree.find(entry => entry.count == null && matchesDocumentPath(words, root + entry.path));
    if (match) folder = match.parent;
  }
  state.openFolder = tree.findLast(entry => entry.count != null && folder.startsWith(entry.path))?.path || "";
  if (!file || state.openFolder.startsWith(path)) return file;
  addresses.length = 1;
  remember();
}

function folderButton(parent, entry, selected) {
  const state = addresses[0], expanded = state.openFolder.startsWith(entry.path), id = "folder:" + entry.path;
  const node = button(parent, id, null, () => {
    const top = node.getBoundingClientRect().top;
    state.openFolder = expanded ? entry.parent : entry.path;
    if (selected && !state.openFolder.startsWith(parentFolder(selected.name))) {
      addresses.length = 1;
      remember();
    }
    drawDetail();
    const row = find(id);
    const preview = view.querySelector(".list-preview");
    preview.scrollTop += row.getBoundingClientRect().top - top;
    row.focus({preventScroll:true});
  }, "file-button folder");
  node.append($("#kind-folder").content.cloneNode(true));
  element("span", node, entry.name);
  element("small", node, count(entry.count, "file"));
  element("i", node).setAttribute("aria-hidden", "true");
  node.style.setProperty("--depth", entry.depth);
  node.setAttribute("aria-expanded", String(expanded));
}

const fileHeadingObserver = typeof ResizeObserver === "function" && new ResizeObserver(entries => {
  for (const {target} of entries) {
    if (target.parentElement) sizeFileHeading(target.parentElement, target);
  }
});

function sizeFileHeading(preview, heading) {
  preview.style.setProperty("--heading-height", heading.offsetHeight + "px");
}

function measureFileHeading(preview, heading) {
  sizeFileHeading(preview, heading);
  if (fileHeadingObserver) {
    fileHeadingObserver.disconnect();
    fileHeadingObserver.observe(heading);
  }
}

function fileRows(files, parent, selected, title, tree, words, root) {
  const buttons = folded ? element("div", parent, null, "file-buttons") : parent;
  const byName = new Map(files.map(file => [file.name, file]));
  const rows = tree ? tree.filter(entry => addresses[0].openFolder.startsWith(entry.parent)) : files.map(file => ({file, name:file.name, path:file.name, parent:"", depth:0}));
  for (const entry of rows) {
    if (entry.count != null) {
      folderButton(buttons, entry, selected);
      continue;
    }
    const file = entry.file || byName.get(entry.path);
    const id = "file:" + file.address, source = "detail:" + id, chosen = selected === file;
    const head = chosen && !folded ? element("div", buttons, null, "file-head") : null;
    if (head) {
      const location = entry.parent ? title + " / " + entry.parent.slice(0, -1).replaceAll("/", " / ") : title;
      element("small", head, location, "file-location");
    }
    const node = button(head || buttons, source, null, event => {
      clearTimeout(closeFileClick);
      const double = !folded && event?.detail === 2;
      if (double && chosen) return setLarge(!scrollBeforeLarge);
      if (chosen && !folded && event?.detail === 1) {
        // Keep the row in place long enough for a second mouse press to switch views.
        const open = addresses[1];
        closeFileClick = setTimeout(() => {
          if (addresses[1] === open) toggleFile(file, source, true);
        }, 250);
      } else {
        toggleFile(file, source, chosen);
        if (double && !chosen) setLarge(true);
      }
    }, "file-button");
    const icon = folded ? file.icon : wideFileIcon(file);
    node.append($("#kind-file-" + icon).content.cloneNode(true));
    element("span", node, entry.name, matchesDocumentPath(words, root + entry.path) ? "found" : "");
    element("small", node, file.sizeText);
    (head || node).style.setProperty("--depth", entry.depth);
    node.setAttribute("aria-pressed", String(chosen));
    if (chosen) {
      node.setAttribute("aria-label", "Close file: " + file.name);
      if (folded) element("span", node, "×").setAttribute("aria-hidden", "true");
    }
    if (head) {
      fileLargeButton(head);
      showFile(file, parent);
      activeFile.body.style.setProperty("--depth", entry.depth);
    }
  }
}

function toggleFile(file, source, chosen) {
  if (chosen && scrollBeforeLarge) setLarge(false);
  const parent = view.querySelector(".list-preview"), top = find(source)?.getBoundingClientRect().top;
  setNotice("");
  if (folded) {
    addresses[0].scroll = parent.scrollTop;
    parent.scrollTop = 0;
  }
  if (chosen) addresses.splice(1);
  else addresses.splice(1, 1, {id:"file:" + file.address, source, title:file.name});
  remember();
  previewScroll = parent.scrollTop;
  drawDetail();
  const current = find(source);
  (folded ? phoneControl : current)?.focus({preventScroll:true});
  if (!folded && current) keepFileRowInView(view.querySelector(".list-preview"), current, top, !chosen);
}

function keepFileRowInView(preview, row, top, opening) {
  const bounds = preview.getBoundingClientRect(), current = row.getBoundingClientRect();
  const belowHeading = preview.querySelector("h2")?.getBoundingClientRect().bottom ?? bounds.top;
  const middle = (bounds.top + bounds.bottom) / 2;
  const target = opening && current.bottom > middle ? belowHeading : Math.max(belowHeading, Math.min(top, bounds.bottom - (current.bottom - current.top)));
  const scroll = preview.scrollTop + current.top - target;
  preview.scrollTop = scroll;
  if (opening && scroll > preview.scrollTop + 1 && activeFile && !activeFile.shown) {
    // The loading line may be too short to scroll the row up until the file arrives.
    activeFile.pendingScroll = {scroll, seen:preview.scrollTop};
  }
}

function fileLargeButton(parent) {
  const larger = button(parent, "large-view", null, () => {
    clearTimeout(closeFileClick);
    setLarge(!scrollBeforeLarge);
    larger.focus({preventScroll:true});
  }, "list-larger");
  markLargeButton(larger);
}

function showFile(file, parent) {
  if (activeFile?.address === file.address) {
    activeFile.scroller = parent;
    const body = activeFile.body;
    // Move the rebuilt rows around the attached body. Moving the body would reload a running frame.
    if (body.parentElement === parent) body.before(...[...parent.children].filter(child => child !== body));
    else parent.append(body);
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

function releaseFileCopy(file) {
  if (!file?.objectUrl) return;
  URL.revokeObjectURL(file.objectUrl);
  delete file.objectUrl;
}

function replaceFile(file, answer, node) {
  const seen = file.scroller.scrollTop, pending = file.pendingScroll;
  const follow = pending && pending.seen === seen;
  const scroll = follow ? pending.scroll : seen;
  delete file.pendingScroll;
  releaseFileCopy(file);
  file.body.textContent = answer.problem || "";
  const download = button(file.body, "download-file", null, () => downloadFile(file, download, label), "file-download");
  download.append($("#kind-download").content.cloneNode(true));
  const label = element("span", download, "Download");
  if (node) file.body.append(node);
  else formattedText(file.body, answer);
  file.scroller.scrollTop = scroll;
  if (node && follow && file.scroller.scrollTop < scroll) {
    const placed = file.scroller.scrollTop;
    const finishScroll = () => {
      if (activeFile === file && !folded && !scrollBeforeLarge && file.scroller.scrollTop === placed) {
        file.scroller.scrollTop = scroll;
      }
    };
    // Pictures and video can gain their full height after the element is attached.
    node.addEventListener("load", finishScroll, {once:true});
    node.addEventListener("loadedmetadata", finishScroll, {once:true});
  }
}

function letterOpening(page, address) {
  const row = page.rows?.find(row => row.id === address.id) ||
    (address.inboxRow && data.letters?.some(letter => "letter:" + letter.id === address.id) && address.inboxRow);
  if (!row || page.read_failed) return {row, waiting:page.read_failed, unavailable:true};
  if (!address.reading) {
    address.reading = readLetter(address.id.slice("letter:".length)).then(opened => {
      if (addresses[0] !== address) return;
      address.opened = opened;
      if (!opened.problem) address.letterReadRevision = row.revision;
      drawDetail();
    });
  }
  const opened = address.opened;
  if (opened?.gone) return {row, unavailable:true};
  return {row, opened:opened && {...row, ...opened}};
}

function fileOpening(page, address) {
  const row = page.rows?.find(row => row.id === address.id);
  if (page.filters && row && !matchesList(row)) return {unavailable:false};
  // A listed artifact can have a problem too, such as an empty folder.
  const waiting = page.failed || !row && page.problems?.some(problem => !problem.id || address.id.endsWith("/" + problem.id));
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
  const control = preview?.querySelector(".list-larger");
  if (open && (!control || narrow())) return;
  const heading = preview?.querySelector(".file-head") || preview?.querySelector("h2");
  const edge = heading?.getBoundingClientRect().bottom;
  const blocks = [...(activeFile?.body.querySelectorAll(".formatted-text :is(h4, h5, p, li, tr, pre)") || [])];
  const reading = blocks.find(block => block.getBoundingClientRect().bottom > edge);
  const bounds = reading?.getBoundingClientRect();
  const fraction = bounds && bounds.top < edge ? (edge - bounds.top) / bounds.height : 0;
  if (open) scrollBeforeLarge = {preview:preview.scrollTop, main:main.scrollTop};
  document.body.classList.toggle("large-view", open);
  if (open) {
    if (reading) preview.scrollTop = 0;
  } else {
    if (preview) preview.scrollTop = scrollBeforeLarge.preview;
    main.scrollTop = scrollBeforeLarge.main;
    scrollBeforeLarge = undefined;
  }
  if (fraction || reading && reading !== blocks[0]) {
    // The line wraps differently when the width changes.
    const now = reading.getBoundingClientRect();
    preview.scrollTop += now.top + now.height * fraction - heading.getBoundingClientRect().bottom + 1;
  }
  if (control) markLargeButton(control);
}

function leaveLarge() {
  if (!scrollBeforeLarge) return false;
  clearTimeout(closeFileClick);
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
