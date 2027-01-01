// File previews, open files and Large view.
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
