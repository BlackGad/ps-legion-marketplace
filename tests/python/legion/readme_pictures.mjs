// The pictures of the README and dashboard guide: what each shows and what it marks. Run through readme_pictures.py.
import {mkdir, readFile, writeFile} from "node:fs/promises";
import {join} from "node:path";
import {setTimeout as delay} from "node:timers/promises";
import {openChrome, until} from "./dashboard_devtools.mjs";

const job = JSON.parse(await readFile(process.argv[2], "utf8"));
// The menu takes 240 px; the pictures show the page beside it, wide enough for its two columns.
const WIDE = 1180;

// The box around everything each mark names. A mark is [number, side of the number, selectors, room].
function find(marks) {
  return marks.map(([number, side, selectors, room]) => {
    const boxes = selectors.flatMap(selector => [...document.querySelectorAll(selector)]).map(node => node.getBoundingClientRect()).filter(box => box.width);
    if (!boxes.length) throw Error("Nothing to mark: " + selectors);
    const x = Math.min(...boxes.map(box => box.left)), y = Math.min(...boxes.map(box => box.top));
    return {number, side, room, x:x + scrollX, y:y + scrollY, w:Math.max(...boxes.map(box => box.right)) - x, h:Math.max(...boxes.map(box => box.bottom)) - y};
  });
}

// Amber outlines with a round number beside each; the rest is slightly dimmed.
function draw(found, room, dim) {
  const width = document.documentElement.scrollWidth, height = Math.max(document.documentElement.scrollHeight, innerHeight);
  const add = (parent, tag, attributes) => {
    const node = parent.appendChild(document.createElementNS("http://www.w3.org/2000/svg", tag));
    for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
    return node;
  };
  const svg = add(document.body, "svg", {width, height, style:"position:absolute;left:0;top:0;z-index:99999;pointer-events:none;overflow:visible"});
  const mask = add(add(svg, "defs", {}), "mask", {id:"holes"});
  add(mask, "rect", {width, height, fill:"white"});
  const frames = found.map(mark => {
    const r = mark.room ?? room;
    return {...mark, x:mark.x - r, y:mark.y - r, w:mark.w + 2 * r, h:mark.h + 2 * r};
  });
  for (const f of frames) add(mask, "rect", {x:f.x, y:f.y, width:f.w, height:f.h, rx:10, fill:"black"});
  add(svg, "rect", {width, height, fill:"#000", opacity:dim, mask:"url(#holes)"});
  for (const f of frames) {
    add(svg, "rect", {x:f.x, y:f.y, width:f.w, height:f.h, rx:10, fill:"none", stroke:"#F5A524", "stroke-width":2});
    const [x, y] = f.side === "top" ? [f.x + 13, f.y - 15] : f.side === "right" ? [f.x + f.w + 15, f.y + 13] : [f.x - 15, f.y + 13];
    add(svg, "circle", {cx:x, cy:y, r:13, fill:"#F5A524"});
    add(svg, "text", {x, y:y + 5.5, "text-anchor":"middle", fill:"#080D18", style:"font:700 16px 'Segoe UI',sans-serif"}).textContent = f.number;
  }
}

// The part of the page from its first element down to the lowest of the last ones.
function region(first, last, above, below) {
  const main = document.querySelector("main").getBoundingClientRect();
  const y = Math.max(0, document.querySelector(first).getBoundingClientRect().top - above);
  const bottom = Math.max(...[...document.querySelectorAll(last)].map(node => node.getBoundingClientRect().bottom));
  return {x:main.left, y, width:main.width, height:bottom + below - y, scale:1};
}

await mkdir(job.profile, {recursive:true});
const browser = await openChrome(job.chrome, job.profile, "--hide-scrollbars", "--lang=en-GB");
const {send} = browser;

async function run(code, ...values) {
  const expression = typeof code === "function" ? "(" + code + ")(..." + JSON.stringify(values) + ")" : code;
  const {result, exceptionDetails} = await send("Runtime.evaluate", {expression, returnByValue:true, awaitPromise:true});
  if (exceptionDetails) throw Error(exceptionDetails.exception?.description ?? exceptionDetails.text);
  return result.value;
}

const wait = condition => until(() => run(condition), "Never true: " + condition, 60000);
const settled = "!!document.querySelector('#view > *') && !document.querySelector('#status').textContent";

async function size(width, height, mobile = false) {
  await send("Emulation.setDeviceMetricsOverride", {width, height, deviceScaleFactor:2, mobile});
}

async function open(width, height, {place = "", mobile = false} = {}) {
  await send("Page.navigate", {url:"about:blank"});
  await size(width, height, mobile);
  const {code} = await (await fetch(job.url + "/code", {method:"POST"})).json();
  const address = job.url + "#code=" + code + (place && "&place=" + place);
  await send("Page.navigate", {url:address});
  await wait("location.href !== 'about:blank' && " + settled);
}

async function choose(page) {
  await run(id => choose(id), page);
  // wait-ok: the page draws the new place after its next read.
  await delay(1500);
  await wait(settled);
}

// Room for the numbers and no focus ring; `css` leaves out what a picture does not talk about.
async function calm(css = "") {
  await run(rules => {
    document.activeElement.blur();
    const style = document.createElement("style");
    style.textContent = "main{padding-left:48px;padding-right:48px} " + rules;
    document.head.append(style);
  }, css);
  // wait-ok: the new rules move the page before it is measured.
  await delay(500);
}

async function save(name, clip) {
  const {data} = await send("Page.captureScreenshot", {format:"png", captureBeyondViewport:true, ...(clip && {clip})});
  await writeFile(join(job.images, "dashboard-" + name + ".png"), Buffer.from(data, "base64"));
}

async function picture(name, clip, marks, room = 7) {
  await run(draw, await run(find, marks), room, 0.3);
  await save(name, clip);
}

const LETTERS = "#view section:has([data-id^='letter:'])";

async function needsYou() {
  await open(WIDE, 1500);
  await wait("!!document.querySelector('.lb') && !!document.querySelector('.ask')");
  // The question about the card brands is opened, so its answer buttons show.
  await run(() => [...document.querySelectorAll(".need-title")].find(node => node.textContent.includes("card brands")).click());
  await wait("!!document.querySelector('.answers button')");
  await calm(".limits-place{display:none} " + LETTERS + "{margin-bottom:34px}");
  const clip = await run(region, "#view h1", "#view .cols .now-inline", 20, 24);
  await picture("needs-you", clip, [[1, "left", [".ask"]], [2, "left", [LETTERS]], [3, "left", ["#view .cols .now-inline"], 5]]);
}

async function guardian() {
  await open(WIDE, 1500);
  await choose("project:" + job.project);
  await wait("!!document.querySelector('.window-story') && !!document.querySelector('.in-work .ms')");
  // The milestone in work is opened, so its tasks show.
  await run(() => document.querySelector(".in-work .ms").click());
  await wait("!!document.querySelector('.in-work .opens-body')");
  await calm("#view .ask, " + LETTERS + ", .in-work:not(:has([data-id^='milestone:'])){display:none} #view .cols .window-story{margin-bottom:28px}");
  const milestones = ".in-work:has([data-id^='milestone:'])";
  const clip = await run(region, "#view header", "#view .cols .r, " + milestones, 20, 24);
  await picture("guardian", clip, [[1, "left", [".window-story"]], [2, "left", [".cols .now-part", ".cols .r"]], [3, "top", [milestones, milestones + " .row"]]], 6);
}

async function goals() {
  await open(WIDE, 1700, {place:job.project + "/goals/goal:" + job.goal});
  await wait("!!document.querySelector('.goal-part.closing')");
  await calm(".list-preview{max-height:none} .list-view:has(.list-preview){grid-template-columns:minmax(0,8fr) minmax(0,9fr); gap:40px} "
    + ".list-preview .goal-part.closing, .list-preview .goal-pack, .goal-preview .label{display:none}");
  // The stylesheet rules above do not reach these two: a heading keeps its section, and one link stays.
  await run(() => {
    [...document.querySelectorAll(".goal-part h5")].find(node => node.textContent === "Closing steps").parentElement.style.display = "none";
    document.querySelector(".goal-pack").remove();
  });
  const clip = await run(region, "#view header", ".goal-part", 18, 30);
  await picture("goals", clip, [
    [1, "left", [".list-rows .goal-state > *"], 12],
    [2, "left", [".goal-part.milestone.active > *", ".goal-part.task > *"], 4],
    [3, "left", [".goal-part.milestone.planned > *"], 4],
  ]);
}

async function artifacts() {
  await open(WIDE, 900, {place:job.project + "/artifacts/" + job.drawing + "/checkout.svg"});
  await wait("document.querySelector('.svg-image')?.naturalWidth > 0");
  await calm(".list-preview{max-height:none} .list-view:has(.list-preview){grid-template-columns:minmax(0,7fr) minmax(0,8fr); gap:40px} "
    + ".pack-row .it{grid-template-columns:18px minmax(0,1fr) 136px}");
  const clip = await run(region, "#view header", ".svg-image", 18, 30);
  await picture("artifacts", clip, [[1, "left", [".list-rows .pack-row"]], [2, "left", [".file-content .svg-image"]], [3, "right", ["[data-id^='artifact-user:']"], 3]], 6);
}

async function limits() {
  // The countdowns start from the same moment as the invented reset times.
  const clock = await send("Page.addScriptToEvaluateOnNewDocument", {source:"Date.now = () => " + job.limitsNow});
  await open(WIDE, 900);
  await wait("!!document.querySelector('.lb')");
  await calm("#view .ask, " + LETTERS + ", #view .cols{display:none} #view .limits-place{margin:34px 0 0} #view .limits .lb{margin-top:12px} "
    + "#view .lims{gap:34px; grid-template-columns:repeat(3,minmax(0,1fr))}");
  const clip = await run(region, "#view .limits h2", "#view .lims", 24, 28);
  await picture("limits", clip, [[1, "left", [".limits .lb.low"]], [2, "left", [".limit-cell:nth-child(2) .lb:last-child"]], [3, "left", [".limit-cell:nth-child(3) .lb"]]], 5);
  await send("Page.removeScriptToEvaluateOnNewDocument", clock);
}

// Two pages at a phone's width, then both inside plain phone frames.
async function phone() {
  const screens = [];
  for (const [page, marks] of [["", [[1, "left", [".fold.need"]]]], ["project:" + job.project, [[2, "right", [".window-story"]]]]]) {
    await open(390, 740, {mobile:true});
    await wait("!!document.querySelector('#view .fold')");
    if (page) await choose(page);
    // The picture shows "Needs you" open on the first screen and "Now" open on the second.
    await run(shown => {
      for (const fold of document.querySelectorAll("#view details.fold")) {
        fold.open = fold.querySelector("summary").dataset.id === shown;
      }
      document.activeElement.blur();
    }, page ? "fold:now" : "fold:needs-you");
    if (page) await wait("!!document.querySelector('.window-story')?.checkVisibility()");
    // wait-ok: the folds close before the page is measured.
    await delay(500);
    const found = await run(find, marks);
    const {data} = await send("Page.captureScreenshot", {format:"png"});
    screens.push({data, found});
  }
  const frames = screens.map(({data}, index) => {
    const x = 40 + 466 * index;
    return `<div style="position:absolute;left:${x}px;top:20px;width:390px;height:740px;padding:14px;background:#1B2330;border:2px solid #4A586C;border-radius:52px">`
      + `<img src="data:image/png;base64,${data}" style="display:block;width:390px;height:740px;border-radius:38px"></div>`;
  }).join("");
  await size(964, 808);
  await send("Page.navigate", {url:"about:blank"});
  await wait("location.href === 'about:blank' && !!document.body && !document.body.firstChild");
  await run(html => {
    document.body.style.cssText = "margin:0;width:964px;height:808px;background:#080D18";
    document.body.innerHTML = html;
  }, frames);
  await wait("[...document.images].every(image => image.complete && image.naturalWidth)");
  // A screen starts 16 px inside its frame.
  const placed = screens.flatMap(({found}, index) => found.map(mark => ({...mark, x:mark.x + 56 + 466 * index, y:mark.y + 36})));
  await run(draw, placed, 5, 0);
  await save("phone");
}

async function letters() {
  await open(WIDE, 1200);
  await choose("letters");
  await wait("!!document.querySelector(\"[data-id='letter:" + job.letter + "']\")");
  await run(id => document.querySelector(`[data-id='letter:${id}']`).click(), job.letter);
  await wait("!!document.querySelector('.letter-acts .act-delete') && !!document.querySelector('.file-button')");
  await calm(".list-preview{max-height:none} .list-view:has(.list-preview){grid-template-columns:minmax(0,7fr) minmax(0,8fr); gap:40px}");
  const clip = await run(region, "#view header", ".list-rows, .list-preview", 18, 30);
  await picture("letters", clip, [
    [1, "left", [".list-rows .it"], 6],
    [2, "left", [".letter-text", ".files-line", ".file-button"], 5],
    [3, "left", ["[data-id^='keep:']"], 3],
    [4, "left", ["[data-id='letter-give']", "[data-id='letter-put-back']", "[data-id='letter-delete']"], 3],
  ]);
}

async function backlog() {
  await open(WIDE, 1100, {place:job.project + "/backlog/" + job.backlog});
  await wait("!!document.querySelector('.list-preview .list-quote') && !!document.querySelector('.list-preview .goal-pack')");
  await calm(".list-preview{max-height:none} .list-view:has(.list-preview){grid-template-columns:minmax(0,7fr) minmax(0,8fr); gap:40px}");
  const clip = await run(region, "#view header", ".list-rows, .list-preview", 18, 30);
  await picture("backlog", clip, [
    [1, "left", [".list-filters [data-id^='filter:']"], 5],
    [2, "left", [".list-rows .it"], 6],
    [3, "left", [".list-preview h4", ".list-preview .list-quote", ".list-preview .packs"], 6],
  ]);
}

async function documents() {
  await open(WIDE, 1100, {place:job.project + "/documents/checkout.md"});
  await wait("!!document.querySelector('.file-content .formatted-text') && !!document.querySelector('[data-id=\"large-view\"]')");
  await calm(".list-preview{max-height:none} .list-view:has(.list-preview){grid-template-columns:minmax(0,6fr) minmax(0,9fr); gap:40px}");
  const clip = await run(region, "#view header", ".list-rows, .list-preview", 18, 30);
  await picture("documents", clip, [
    [1, "left", [".pack-search"], 6],
    [2, "left", [".list-rows .it"], 6],
    [3, "left", [".list-preview h2", "[data-id='large-view']", ".file-head", ".file-content"], 6],
  ]);
}

async function history() {
  await open(WIDE, 1100, {place:job.project + "/history/" + job.history});
  await wait("!!document.querySelector('.list-preview .goal-pack') && !!document.querySelector('.list-group')");
  await calm(".list-preview{max-height:none} .list-view:has(.list-preview){grid-template-columns:minmax(0,7fr) minmax(0,8fr); gap:40px}");
  const clip = await run(region, "#view header", ".list-rows, .list-preview", 18, 30);
  await picture("history", clip, [
    [1, "left", [".list-filters [data-id^='filter:']"], 5],
    [2, "left", [".list-rows .list-group", ".list-rows .it"], 6],
    [3, "left", [".list-preview .history-text", ".list-preview .list-quote", ".list-preview .goal-part", ".list-preview .packs"], 6],
  ]);
}

async function guardianPage() {
  await open(WIDE, 1400);
  await choose("guardian:river");
  await wait("!!document.querySelector('.windows .window-story') && !!document.querySelector('.guardian-now .now-inline') && !!document.querySelector('.at')");
  await calm("#view .ask, " + LETTERS + "{display:none}");
  const clip = await run(region, "#view header", ".guardian-now .now-inline, .at", 18, 28);
  await picture("guardian-page", clip, [
    [1, "left", [".windows .window-story"], 6],
    [2, "left", [".guardian-now .now-inline"], 6],
    [3, "left", [".cols > div:last-child section"], 6],
  ]);
}

try {
  await send("Page.enable");
  // The page's own policy refuses the styles added for a picture.
  await send("Page.setBypassCSP", {enabled:true});
  for (const take of [needsYou, guardian, goals, artifacts, limits, phone, letters, backlog, documents, history, guardianPage]) {
    console.log("picture: " + take.name);
    await take();
  }
} finally {
  await browser.close();
}
