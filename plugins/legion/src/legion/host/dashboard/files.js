// File previews, open files and Large view.
function fileListPreview(preview, row, id, heading) {
  preview.classList.add("file-preview");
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
  if (!file) {
    setLarge(false);
    releaseFileCopy(activeFile);
    activeFile?.body.remove();
    activeFile = null;
  }
  fileRows(row.files, preview, file, row.title);
  if (folded && file) {
    heading.textContent = file.name;
    showFile(file, preview);
  }
  if (!folded) measureFileHeading(preview, heading);
}

const fileReadProblem = "{fileReadProblem}";
let closeFileClick;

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

function fileRows(files, parent, selected, title) {
  const buttons = folded ? element("div", parent, null, "file-buttons") : parent;
  for (const file of files || []) {
    const id = "file:" + file.address, source = "detail:" + id, chosen = selected === file;
    const head = chosen && !folded ? element("div", buttons, null, "file-head") : null;
    if (head) element("small", head, title, "file-location");
    const node = button(head || buttons, source, null, event => {
      clearTimeout(closeFileClick);
      const double = !folded && event?.detail === 2;
      if (double && chosen) return setLarge(!scrollBeforeLarge);
      if (chosen && !folded && event?.detail === 1) {
        // Keep the row in place long enough for a second mouse press to switch views.
        const open = addresses[1];
        closeFileClick = setTimeout(() => {
          if (addresses[1] === open) toggleFile(file, source, true);
        }, 500);
      } else {
        toggleFile(file, source, chosen);
        if (double && !chosen) setLarge(true);
      }
    }, "file-button");
    node.append($("#kind-file-" + file.icon).content.cloneNode(true));
    element("span", node, file.name);
    element("small", node, file.sizeText);
    node.setAttribute("aria-pressed", String(chosen));
    if (chosen) {
      node.setAttribute("aria-label", "Close file: " + file.name);
      if (folded) element("span", node, "×").setAttribute("aria-hidden", "true");
    }
    if (head) {
      fileLargeButton(head);
      showFile(file, parent);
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
  drawPanel();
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
  const scroll = pending?.seen === seen ? pending.scroll : seen;
  delete file.pendingScroll;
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
  const control = preview?.querySelector(".list-larger");
  if (open && (!control || narrow())) return;
  const heading = preview?.querySelector(".file-head");
  const edge = heading?.getBoundingClientRect().bottom;
  const blocks = [...(activeFile?.body.querySelectorAll(".formatted-text > *") || [])];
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
  if (!scrollBeforeLarge || panel.open) return false;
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
