// Elements, formatted text, diagrams and labels.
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

function description(parent, text) {
  if (text) element("div", parent, text, "description muted");
}
