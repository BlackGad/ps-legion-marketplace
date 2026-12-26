from legion.console._style import BROWSER_STYLE

PAGE = (
    """<!DOCTYPE html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width">
<title>Legion Dashboard</title>
<style nonce="{nonce}">"""
    + BROWSER_STYLE
    + """</style>
<h1>Legion Dashboard</h1>
<nav aria-label="Dashboard views" hidden>
  <button type="button" id="switch"></button>
  <button type="button" id="back">Back</button>
</nav>
<p id="status" role="status"></p>
<main tabindex="-1"></main>
<script nonce="{nonce}">
let key, by, project;
const view = document.querySelector("main");
const nav = document.querySelector("nav");
const toggle = document.querySelector("#switch");
const back = document.querySelector("#back");
const status = document.querySelector("#status");
const reopen = "Run legion dashboard --browser again.";
const stale = "The dashboard is not up to date.";
let previous = "", timer, staleTimer, lastGood = 0, attempt = 0, reading = false, changed = true;

function showStatus(message) {
  if (status.textContent !== message) status.textContent = message;
}

function showStale() {
  if (key && !document.hidden && lastGood && Date.now() - lastGood >= 15000 && !status.textContent.includes(stale))
    showStatus([status.textContent, stale].filter(Boolean).join(" "));
}

function request(path, bearer) {
  return fetch(path, {headers: {Authorization: "Bearer " + bearer}, mode: "same-origin", credentials: "omit", redirect: "error"});
}

async function read() {
  showStale();
  clearTimeout(timer);
  if (!key || document.hidden || reading) return;
  reading = true;
  changed = false;
  const opening = attempt, started = performance.now();
  let serviceMs = Infinity, retry;
  const query = new URLSearchParams({by});
  if (project !== null) query.set("project", project);
  try {
    const reply = await request("/dashboard/view?" + query, key);
    if (opening !== attempt) return;
    serviceMs = Number(reply.headers.get("Dashboard-Read-Ms") ?? Infinity);
    if (reply.status === 202) retry = 300;
    if (reply.status === 403) {
      key = null;
      showStatus(reopen);
    } else if (!changed && reply.status !== 202) {
      if (reply.status === 404) {
        showStatus("This project is no longer available.");
      } else if (reply.ok) {
        const html = await reply.text();
        if (opening !== attempt) return;
        if (!changed && html !== previous) {
          const focus = view.contains(document.activeElement) ? document.activeElement.getAttribute("href") : null;
          const {scrollX, scrollY} = window;
          view.innerHTML = html;
          previous = html;
          if (focus !== null) {
            const link = [...view.querySelectorAll("a")].find(item => item.getAttribute("href") === focus);
            (link || view).focus({preventScroll: true});
          }
          window.scrollTo(scrollX, scrollY);
        }
        if (!changed) {
          showStatus("");
          lastGood = Date.now();
          clearTimeout(staleTimer);
          staleTimer = setTimeout(showStale, 15000);
        }
      } else {
        showStatus("Read failed. The dashboard is not up to date.");
      }
    }
  } catch {
    if (opening === attempt) showStatus(stale + " " + reopen);
  } finally {
    reading = false;
    const pause = Math.max(2000, 10 * Math.min(serviceMs, performance.now() - started));
    if (key && !document.hidden) timer = setTimeout(read, changed ? 0 : (retry ?? pause));
  }
}

function navigate() {
  toggle.textContent = by === "guardian" ? "By project" : "By Guardian";
  back.hidden = project === null;
  changed = true;
  read();
}
toggle.onclick = () => {
  by = by === "guardian" ? "project" : "guardian";
  project = null;
  navigate();
};
back.onclick = () => {
  project = null;
  toggle.focus({preventScroll: true});
  navigate();
};
view.onclick = event => {
  const link = event.target.closest("a");
  if (!link) return;
  event.preventDefault();
  project = new URL(link.href).searchParams.get("project");
  view.focus({preventScroll: true});
  navigate();
};
document.addEventListener("visibilitychange", read);
async function openView() {
  const opening = new URLSearchParams(location.hash.slice(1));
  history.replaceState(null, "", location.pathname);
  const code = opening.get("code"), current = ++attempt;
  key = null;
  nav.hidden = true;
  if (!code) return showStatus(reopen);
  try {
    const reply = await request("/dashboard/key", code);
    if (!reply.ok) throw new Error();
    const grant = await reply.json();
    if (current !== attempt) return;
    key = grant.key;
  } catch {
    if (current === attempt) showStatus(reopen);
    return;
  }
  nav.hidden = false;
  by = opening.get("by") === "project" ? "project" : "guardian";
  project = opening.get("project");
  showStatus("Loading…");
  navigate();
}
window.addEventListener("hashchange", openView);
openView();
</script>
"""
)
