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
let previous = "", timer, reading = false, changed = true;

function showStatus(message) {
  if (status.textContent !== message) status.textContent = message;
}

async function read() {
  clearTimeout(timer);
  if (!key || document.hidden || reading) return;
  reading = true;
  changed = false;
  const requestedKey = key;
  const query = new URLSearchParams({by});
  if (project !== null) query.set("project", project);
  try {
    const reply = await fetch("/dashboard/view?" + query, {
      headers: {Authorization: "Bearer " + requestedKey}, mode: "same-origin", credentials: "omit", redirect: "error"
    });
    if (key !== requestedKey) return;
    if (reply.status === 403) {
      key = null;
      showStatus(reopen);
    } else if (!changed && reply.status !== 202) {
      if (reply.status === 404) {
        showStatus("This project is no longer available.");
      } else if (reply.ok) {
        const html = await reply.text();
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
        if (!changed) showStatus("");
      } else {
        showStatus("Read failed. The dashboard is not up to date.");
      }
    }
  } catch {
    showStatus("The dashboard is not up to date. " + reopen);
  } finally {
    reading = false;
    if (key && !document.hidden) timer = setTimeout(read, changed ? 0 : 2000);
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
function openView() {
  const opening = new URLSearchParams(location.hash.slice(1));
  history.replaceState(null, "", location.pathname);
  key = opening.get("key");
  nav.hidden = !key;
  if (!key) {
    showStatus(reopen);
    return;
  }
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
