// Service requests, sign-in and dashboard startup.
// Every change of the sign-in empties the field. While a token is checked, nobody can give another one.
function emptyForm(checking = false) {
  tokenField.value = "";
  tokenField.disabled = $("#sign-in").disabled = checking;
}

function showSignIn(error = "") {
  emptyForm();
  signed.hidden = true;
  signedName.textContent = "";
  $("#sign-warning").hidden = location.protocol === "https:";
  signError.textContent = error;
  signin.hidden = false;
  // A disabled field loses the keyboard, so give it back.
  tokenField.focus();
}

function signIn() {
  // An empty field tries the token that the tab kept while Legion could not read its tokens.
  const token = tokenField.value.trim() || recall()?.key;
  if (!token) return showSignIn("Paste a token first.");
  // A header cannot carry every character, and no token has other ones.
  if (!/^[!-~]+$/.test(token)) return showSignIn(wrongToken);
  showSignIn();
  emptyForm(true);
  attempt++;
  [key, by, selection, previous] = [token, "project", "all", null];
  remember();
  setStatus("Loading…");
  navigate();
  readLimits();
}

// Clears all the page shows and holds. A new attempt drops the replies still on their way.
function endSignIn(error, keepToken = false) {
  if (!keepToken) forget();
  key = null;
  menuOpen = false;
  menuOwner = undefined;
  returningTo = undefined;
  inlineItems.clear();
  inlinePlace = null;
  clearInlineSpace();
  diagrams.clear();
  attempt++;
  clearTimeout(timer);
  clearTimeout(quotaTimer);
  closeDetail(false, false);
  data = display = projectView = historyPage = artifacts = documentsPage = lettersPage = letterCount = guardianRepairs = quietIds = sentAnswers = overview = previous = quota = undefined;
  work = [];
  workById = new Map();
  for (const child of [...view.children]) if (child !== packSearch && child !== rangeEditor) view.removeChild(child);
  nav.replaceChildren();
  [selection, listFilter, rangeDates, packRows, packEmpty, pinFocus] = ["all", "all", [], [], null, null];
  packSearch.value = "";
  packSearch.hidden = rangeEditor.hidden = true;
  [quotaDue, quotaFailed] = [0, false];
  answerNotice = canAnswer = undefined;
  sendingAnswers.clear();
  changedAnswers.clear();
  replacedAnswers.clear();
  setStatus("");
  setNotice("");
  showSignIn(error);
}

$("#signin form").onsubmit = event => { event.preventDefault(); signIn(); };
$("#sign-out").onclick = () => endSignIn("");

async function sendAnswer(need, number) {
  if (sendingAnswers.has(need.id)) return;
  const opening = attempt;
  const seen = new Set(data.needs.map(question => question.id));
  sendingAnswers.add(need.id);
  changedAnswers.delete(need.id);
  if (answerNotice?.need.id === need.id) answerNotice = null;
  setNotice("");
  draw();
  let reply;
  try {
    const body = JSON.stringify({need:need.id, answer:number, confirmed:need.confirmed});
    reply = await request("/dashboard/answer", key, {method:"POST", referrerPolicy:"same-origin", body});
    if (opening !== attempt) return;
    if (reply.status === 404) replacedAnswers.set(need, seen);
    else if (reply.status === 409) {
      const first = await reply.json();
      if (opening !== attempt) return;
      answerNotice = {need, refused:true, text:first.detail};
    } else if (reply.status !== 204) throw new Error();
  } catch {
    const unknown = !reply || (outside && reply.status >= 500 && reply.status < 600);
    const text = unknown ? "Legion does not know yet whether the answer was sent." : "The answer could not be sent. Try again.";
    if (opening === attempt) answerNotice = {need, text, postStopped:!unknown && reply?.status === 503};
  } finally {
    if (opening === attempt) {
      sendingAnswers.delete(need.id);
      setNotice();
      previous = undefined;
      navigate();
    }
  }
}

async function readLetter(id) {
  try {
    const reply = await request("/dashboard/letter?" + new URLSearchParams({id}), key);
    if (reply.status === 404) return {gone:true};
    const result = await reply.json();
    if (typeof result.text === "string") return result;
    if (result.detail) return {problem:result.detail};
  } catch {
    // A connection or response failure leaves the letter row available.
  }
  return {problem:"Could not read this letter. Try again."};
}

const unknownLetterChange = "Legion does not know yet whether this was done.";

function closeChangedLetter(state, message) {
  if (state.from) {
    addresses.length = 1;
    backDetail();
  } else {
    const row = find(state.source);
    const next = row?.nextElementSibling || row?.previousElementSibling;
    closeDetail(false, false);
    row?.remove();
    restoreFocus(next || find("filter:" + listFilter));
  }
  setNotice(message);
}

function letterActionFocus(id) {
  if (id.startsWith("letter-give:")) return find("letter-give");
  if (id === "letter-keep-it" || id === "letter-delete-final") return find("letter-delete");
  if (id === "letter-put-back") return find("letter-give") || find("letter-delete");
}

async function changeDashboardLetter(state, fields) {
  const opening = attempt;
  const focus = document.activeElement.dataset.id;
  state.changing = true;
  state.letterQuestion = null;
  state.letterResult = null;
  setNotice("");
  drawDetail();
  try {
    const reply = await request("/dashboard/letter/change", key, {method:"POST", referrerPolicy:"same-origin", body:JSON.stringify(fields)});
    const result = await reply.json();
    if (addresses[0] !== state) return;
    if (typeof result.detail !== "string") throw new Error();
    if (reply.status === 404 || (reply.ok && fields.action === "delete")) closeChangedLetter(state, result.detail);
    else state.letterResult = {text:result.detail, refused:!reply.ok, revision:reply.headers.get("Legion-Letter-Revision")};
  } catch {
    if (addresses[0] === state) state.letterResult = {text:unknownLetterChange, refused:true};
  } finally {
    state.changing = false;
    if (addresses[0] === state) {
      drawDetail();
      view.querySelector(".act-result")?.scrollIntoView({block:"nearest"});
      if (focus?.startsWith("letter-") && document.activeElement === document.body) restoreFocus(find(focus) || letterActionFocus(focus) || find("close-preview"));
    }
    if (opening === attempt) navigate();
  }
}

async function saveLetter(state) {
  const id = state.id.slice("letter:".length), focus = document.activeElement.dataset.id === "keep:" + state.id;
  state.saving = true;
  drawDetail();
  try {
    const reply = await request("/dashboard/keep", key, {method:"POST", referrerPolicy:"same-origin", body:JSON.stringify({id}), signal:undefined});
    if (addresses[0] !== state) return;
    if (reply.status === 404) {
      state.opened = await readLetter(id);
      if (addresses[0] === state && !state.opened.gone) setNotice("Nothing is at this address.");
    } else if (reply.status === 204) {
      state.opened.keep = {...state.opened.keep, saved:true};
      setNotice("");
    } else {
      const result = await reply.json();
      if (addresses[0] === state) setNotice(result.detail);
    }
  } catch {
    if (addresses[0] === state) {
      setNotice(unknownLetterChange);
      navigate();
    }
  } finally {
    state.saving = false;
    if (addresses[0] === state) {
      drawDetail();
      if (focus && document.activeElement === document.body) restoreFocus(find("keep:" + state.id));
    }
  }
}

async function refreshLetterKeep(state, revision) {
  if (!state?.opened || state.saving || state.changing) return false;
  if (!state.opened.keep && (!revision || state.letterReadRevision === revision)) return false;
  const previous = state.opened, oldKeep = previous.keep;
  const fresh = await readLetter(state.id.slice("letter:".length));
  if (addresses[0] !== state || state.saving || state.changing || state.opened !== previous || previous.keep !== oldKeep || fresh.problem) return false;
  state.letterReadRevision = revision;
  if (!fresh.gone && !previous.problem && JSON.stringify(oldKeep) === JSON.stringify(fresh.keep)) return false;
  state.opened = fresh;
  return true;
}

async function pinPack(pack, keyboard) {
  const body = JSON.stringify({place:pack.address, pinned:!pack.pinned});
  try {
    const reply = await request("/dashboard/pin", key, {method:"POST", referrerPolicy:"same-origin", body});
    if (reply.status !== 204) throw new Error();
    setNotice("");
    pinFocus = keyboard ? "pin:" + pack.address : null;
    navigate();
  } catch {
    setNotice("The pin could not be saved. Try again.");
  }
}

async function readFile(file) {
  file.retry = false;
  try {
    const reply = await request("/dashboard/file?" + new URLSearchParams({place:file.address}), key);
    if (activeFile !== file) return;
    // Too large or not text: the answer says why. Any other failure reads as unreadable.
    if (reply.status === 413 || reply.status === 415) {
      const {detail} = await reply.json();
      if (activeFile !== file) return;
      replaceFile(file, {problem:detail});
      file.shown = false;
      return;
    }
    if (!reply.ok) throw new Error();
    const tag = {picture:"img", sound:"audio", video:"video"}[file.kind];
    if (tag && /^(image|audio|video)\//.test(reply.headers?.get("Content-Type") || "")) {
      const copy = await reply.blob();
      if (activeFile !== file) return;
      const media = document.createElement(tag);
      if (tag === "img") media.alt = file.name;
      else {
        media.controls = true;
        media.preload = "none";
      }
      media.onerror = () => {
        file.shown = false;
        if (activeFile === file) replaceFile(file, {problem:tag === "img" ? fileReadProblem : "Your browser cannot play this file."});
      };
      replaceFile(file, {}, media);
      file.objectUrl = URL.createObjectURL(copy);
      media.src = file.objectUrl;
      file.shown = true;
      return;
    }
    const answer = await reply.json();
    if (activeFile !== file) return;
    if (["page", "svg"].includes(file.kind) && /^dt-[0-9a-f]{64}$/.test(answer.box)) {
      const node = document.createElement(file.kind === "svg" ? "img" : "iframe");
      if (file.kind === "svg") {
        node.alt = file.name;
        node.className = "svg-image";
        node.onerror = () => {
          if (activeFile !== file) return;
          file.shown = false;
          replaceFile(file, {problem:fileReadProblem});
        };
      } else {
        node.title = file.name;
        node.setAttribute("sandbox", answer.scripts === false ? "" : "allow-scripts");
      }
      node.src = "/dashboard/box?" + new URLSearchParams({page:answer.box});
      replaceFile(file, {}, node);
      file.shown = true;
    } else {
      replaceFile(file, answer);
      file.shown = Array.isArray(answer.parts);
    }
  } catch {
    if (activeFile !== file) return;
    if (file.shown) file.retry = true;
    else replaceFile(file, {problem:fileReadProblem});
  }
}

async function downloadFile(file, button, label) {
  if (button.disabled) return;
  const opening = attempt;
  const controller = new AbortController();
  let idleTimer;
  const resetTimeout = () => {
    clearTimeout(idleTimer);
    idleTimer = setTimeout(() => controller.abort(), 15000);
  };
  button.disabled = true;
  label.textContent = "Downloading…";
  setNotice("");
  resetTimeout();
  try {
    const reply = await request("/dashboard/file?" + new URLSearchParams({place:file.address, download:"true"}), key, {signal:controller.signal});
    if (opening !== attempt) return;
    resetTimeout();
    if (reply.status === 413) {
      const {detail} = await reply.json();
      if (opening === attempt) setNotice(detail);
      return;
    }
    if (!reply.ok || !reply.headers.get("Content-Disposition")?.startsWith("attachment;")) throw new Error();
    const body = reply.body?.pipeThrough(new TransformStream({
      transform(chunk, stream) {
        resetTimeout();
        stream.enqueue(chunk);
      },
    }));
    const copy = await new Response(body, {headers:{"Content-Type":"application/octet-stream"}}).blob();
    if (opening !== attempt) return;
    const url = URL.createObjectURL(copy);
    const link = document.createElement("a");
    link.href = url;
    link.download = file.name.split("/").at(-1);
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  } catch {
    if (opening === attempt) setNotice(controller.signal.aborted ? "The download timed out. Try again." : fileReadProblem);
  } finally {
    clearTimeout(idleTimer);
    button.disabled = false;
    label.textContent = "Download";
  }
}

async function request(path, bearer, options = {}) {
  const opening = attempt;
  const headers = {Authorization:"Bearer " + bearer, ...(options.body && {"Content-Type":"application/json"})};
  const reply = await fetch(path, {headers, mode:"same-origin", credentials:"omit", redirect:"error", signal:AbortSignal.timeout(15000), ...options});
  if (outside && opening === attempt) {
    if (reply.status === 401) endSignIn(wrongToken);
    // A failed write reads again to resolve its result and check the token store.
    if (!["/dashboard/answer", "/dashboard/keep", "/dashboard/pin", "/dashboard/letter/change"].includes(path) &&
      reply.status === 503 && reply.headers.get("Legion-Token-Store") === "unavailable") endSignIn(unreadableTokens, true);
  }
  return reply;
}

async function readLimits() {
  clearTimeout(quotaTimer);
  if (!key || document.hidden) return;
  for (const node of document.querySelectorAll(".quota-status")) node.textContent = quotaStatus();
  const now = Date.now();
  for (const node of document.querySelectorAll(".quota-countdown")) node.textContent = quotaCountdown(Number(node.dataset.resetAt), now);
  if (quotaReading) return;
  let delay = quotaDue - performance.now();
  if (delay > 0) {
    quotaTimer = setTimeout(readLimits, Math.min(delay, 30000));
    return;
  }
  quotaReading = true;
  const opening = attempt;
  delay = limitsInterval;
  try {
    const reply = await request("/dashboard/limits", key);
    if (reply.status === 202) {
      delay = 1000;
      return;
    }
    if (!reply.ok) throw new Error();
    const answer = await reply.json();
    if (attempt !== opening) return;
    quota = answer;
    quotaFailed = answer.failed;
  } catch {
    if (attempt === opening) quotaFailed = true;
  } finally {
    quotaReading = false;
    if (attempt === opening) {
      quotaDue = performance.now() + delay;
      const card = view.querySelector(".limits-place");
      if (delay === limitsInterval && card) drawLimits(card);
    }
    if (key && !document.hidden) quotaTimer = setTimeout(readLimits, attempt === opening ? Math.min(delay, 30000) : 0);
  }
}

function navigate() {
  changed = true;
  read();
}

async function read() {
  clearTimeout(timer);
  if (!key || document.hidden || reading) return;
  reading = true;
  changed = false;
  const opening = attempt, started = performance.now();
  const id = readPlace();
  const current = () => opening === attempt && !changed && id === readPlace();
  let serviceMs = Infinity, retry;
  try {
    const reply = await request("/dashboard/view" + (id ? "?" + new URLSearchParams({place:id}) : ""), key);
    if (!current()) return;
    serviceMs = Number(reply.headers.get("Dashboard-Read-Ms") ?? Infinity);
    if (reply.status === 202) {
      retry = 300;
      return;
    }
    if (reply.status === 403 && !outside) {
      key = null;
      forget();
      setStatus(restarted);
      return;
    }
    if (reply.status === 404) {
      closeDetail();
      if (selection.startsWith("project:") || id.startsWith("guardian:")) selection = "all";
      remember();
      setNotice("This page is no longer available.");
      if (data) draw();
      changed = true;
      return;
    }
    if (!reply.ok) throw new Error();
    const answer = await reply.json();
    if (!current() || sendingAnswers.size || addresses[0]?.changing) return;
    setStatus("");
    canAnswer = !outside || answer.token?.right === "read and answer";
    if (answerNotice) {
      const {need, postStopped, refused} = answerNotice;
      const latest = answer.data.needs.find(question => question.id === need.id);
      if (!canAnswer || latest?.confirmed !== need.confirmed || (answer.display.answers?.[need.id] && !refused) || (postStopped && answer.display.answers)) {
        answerNotice = null;
        setNotice();
      }
    }
    if (outside) {
      emptyForm();
      signin.hidden = true;
      signed.hidden = false;
      signedName.textContent = answer.token.name;
    }
    for (const diagram of document.querySelectorAll(".diagram")) diagram.retryDiagram?.();
    const snapshot = JSON.stringify({...answer.data, read_at:answer.data.read_at.slice(0, 16), display:answer.display, canAnswer});
    const openLetter = addresses[0];
    const revision = answer.display.letters?.rows?.find(row => row.id === openLetter?.id)?.revision;
    const letterChanged = openLetter?.id.startsWith("letter:") && await refreshLetterKeep(openLetter, revision);
    if (!current() || addresses[0]?.changing) return;
    if (previous === snapshot && !pinFocus) {
      if (activeFile?.retry || letterChanged) drawDetail();
      return;
    }
    data = answer.data;
    redrawChangedAnswers(data.needs);
    ({known, work:display = {}, project:projectView, history:historyPage, artifacts, documents:documentsPage, letters:lettersPage, guardian_repairs:guardianRepairs, quiet:quietIds = [], answers:sentAnswers, overview} = answer.display);
    letterCount = answer.display.letter_count;
    work = (data.runs || []).map(run => ({...run, uid:"run:" + run.id, projects:run.project ? [run.project] : []}));
    for (const g of data.guardians) {
      for (const chat of g.conversations) if (chat.window) work.push({...chat, uid:"chat:" + chat.session + ":" + chat.id, guardian:g.id});
    }
    workById = new Map(work.map(item => [item.uid, item]));
    const scrollToPin = pinFocus && document.activeElement.dataset.id === pinFocus;
    draw(true);
    if (returningTo) {
      main.scrollTop = returningTo.main;
      restoreFocus(find(returningTo.focus));
      returningTo = undefined;
    }
    if (scrollToPin) find(pinFocus)?.scrollIntoView({block:"nearest"});
    pinFocus = null;
    previous = snapshot;
  } catch {
    if (current()) {
      // A lost connection is not a sign-out. Before the first view, the sign-in comes back and the token stays.
      if (outside && signed.hidden) endSignIn("Read failed. Try again.", true);
      else setStatus("Read failed. " + stale + " " + silent);
    }
  } finally {
    reading = false;
    const pause = Math.max(2000, 10 * Math.min(serviceMs, performance.now() - started));
    if (key && !document.hidden) timer = setTimeout(read, changed ? 0 : (retry ?? pause));
  }
}

function followDetail(place) {
  if (place === "letters") selection = place;
  const letter = place?.match(/^letters\/([0-9a-f]{32})(?:\/(.+))?$/);
  if (letter) {
    selection = "letters";
    const id = "letter:" + letter[1];
    addresses.push({id, source:id});
    if (letter[2]) addresses.push({id:"file:" + place, source:"detail:file:" + place});
    return;
  }
  const target = place?.match(/^([^/]+)\/(goals|backlog|history|documents|artifacts)\/([\s\S]+)$/);
  if (!target) return;
  const [, owner, page, path] = target, shelf = owner + "/" + page;
  if (page === "artifacts") {
    const slash = path.indexOf("/"), group = slash < 0 ? path : path.slice(0, slash), file = slash < 0 ? "" : path.slice(slash + 1);
    selection = (owner.startsWith("guardian:") ? "" : "project:") + shelf;
    const id = "pack:" + shelf + "/" + group;
    addresses.push({id, source:id});
    if (file) addresses.push({id:"file:" + place, source:"detail:file:" + place});
  } else if (page === "documents") {
    const names = path.split("/");
    if (owner.startsWith("guardian:") || names.some(name => !name || name === "." || name === "..")) return;
    selection = "project:" + shelf;
    const id = `document:${names.length > 1 ? "folder" : "file-text"}:${names[0]}`;
    addresses.push({id, source:id}, {id:"file:" + place, source:"detail:file:" + place});
  } else {
    if (page === "goals" && !/^(goal|milestone|task):/.test(path)) return;
    selection = "project:" + shelf;
    const id = page === "history" ? "history:" : page === "backlog" && !path.startsWith("backlog:") ? "backlog:" + path : path;
    addresses.push({id, place:page === "backlog" ? shelf + "/" + id.slice("backlog:".length) : place, source:page === "history" ? "" : id});
  }
}

async function openView() {
  const opening = new URLSearchParams(outside ? "" : location.hash.slice(1));
  history.replaceState(history.state, "", location.pathname);
  const code = opening.get("code"), current = ++attempt;
  key = null;
  listFilter = "all";
  rangeEditor.hidden = true;
  returningTo = undefined;
  inlinePlace = null;
  clearInlineSpace();
  packSearch.value = "";
  quota = null;
  inlineItems.delete("all|limits");
  quotaDue = 0;
  quotaFailed = false;
  closeDetail();
  setNotice("");
  setStatus(outside ? "" : reopen);
  const asked = opening.has("code");
  // A new opening replaces what the tab kept, also when its code is refused.
  if (asked) forget();
  let tab = asked ? null : recall();
  if (asked) {
    try {
      const reply = await request("/dashboard/key", code, {method:"POST", referrerPolicy:"same-origin"});
      if (!reply.ok) return;
      const grant = await reply.json();
      if (current !== attempt) return;
      tab = {key:grant.key, by:opening.get("by") === "guardian" ? "guardian" : "project", selection:opening.has("project") ? "project:" + opening.get("project") : "all"};
    } catch {
      return;
    }
  }
  if (!tab) {
    if (outside) showSignIn();
    return;
  }
  ({key, by, selection} = tab);
  followDetail(opening.get("place") || tab.place);
  if (!opening.has("place") && addresses[1]) addresses[1].restored = true;
  if (!opening.has("place") && tab.row && tab.row !== addresses[0]?.id) {
    addresses[0] = {id:tab.row, place:addresses[0]?.place, source:tab.row};
  }
  listFilter = tab.listFilter || (selection.endsWith("/history") ? "week" : "all");
  rangeDates = tab.rangeDates || [];
  previous = null;
  remember();
  setStatus("Loading…");
  navigate();
  readLimits();
}

document.addEventListener("visibilitychange", read);
document.addEventListener("visibilitychange", readLimits);
history.scrollRestoration = "manual";
window.addEventListener("popstate", () => {
  if (location.hash) return; // The opening link is handled by hashchange.
  if (!discardingDetailStep && !history.state?.dashboardDetail && addresses.length) backDetail();
  discardingDetailStep = false;
  syncDetailHistory();
});
window.addEventListener("hashchange", openView);
openView();
