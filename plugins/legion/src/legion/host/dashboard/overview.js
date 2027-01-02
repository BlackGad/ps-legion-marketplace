// Overview pages, requests, letters, work and limits.
const runSigns = {
  research: ["id", [["circle", {cx: 6.9, cy: 6.9, r: 4.6}], ["path", {d: "M10.4 10.4l3.6 3.6"}]]],
  plan: ["id", [["path", {d: "M6 4h7.5M6 8h7.5M6 12h5"}], ["path", {d: "M2.6 4h.3M2.6 8h.3M2.6 12h.3", "stroke-width": 2}]]],
  build: ["running", [["circle", {cx: 8, cy: 8, r: 6.2}], ["path", {d: "M6.6 5.4l4 2.6-4 2.6z", fill: "currentColor", stroke: "none"}]]],
  check: ["review", [["path", {d: "M1.5 8S4 3.8 8 3.8 14.5 8 14.5 8 12 12.2 8 12.2 1.5 8 1.5 8z"}], ["circle", {cx: 8, cy: 8, r: 1.9}]]],
};

function svgPart(tag, attributes) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  return node;
}

const runKindLabel = kind => kind ? kind[0].toUpperCase() + kind.slice(1) : "Work";

function runSign(kind) {
  const [color, parts] = runSigns[kind];
  const sign = svgPart("svg", {viewBox: "0 0 16 16", class: "run-kind-sign " + color, role: "img", "aria-label": runKindLabel(kind)});
  for (const [tag, attributes] of parts) sign.append(svgPart(tag, attributes));
  return sign;
}

function accountName(parent, name, color) {
  if (color) {
    const dot = element("i", parent);
    dot.style.backgroundColor = color;
    dot.setAttribute("aria-hidden", "true");
  }
  parent.append(name);
}

function paragraphs(parent, text, style) {
  for (const paragraph of text.split(/\r?\n(?:[ \t]*\r?\n)+/)) element("p", parent, paragraph, style);
}

function windowStory(parent, item, prefix, showProjects = false) {
  const {label, color, storyLine, accountColor, age} = display[item.uid];
  const name = guardian(item.guardian), title = itemTitle(item);
  const story = item.story?.trim() || "";
  const [first, ...lines] = story.split(/\r?\n/);
  const rest = lines.join("\n").trim();
  const box = element("div", parent, null, "window-story opens");
  const id = prefix + item.uid;
  const toggle = rest ? button(box, id, null, null, "story-toggle") : null;
  if (toggle) toggle.setAttribute("aria-label", [name + " · " + title, item.working != null ? label : "", age, first].filter(Boolean).join(" · "));
  const head = element("div", box, null, "story-head opens-head");
  const text = element("span", head, null, "story-lead");
  const top = element("span", text, null, "top");
  const subject = element("span", top, null, "window-title opens-title");
  subject.title = name + " · " + title;
  element("span", subject, name, "guardian");
  subject.append(" · " + title);
  const status = element("span", top, null, "window-status");
  if (item.working != null) element("span", status, label, "pill " + (color === "running" ? "wk" : "sb"));
  element("span", status, age);
  if (showProjects && item.projects.length) {
    const projects = element("span", status, null, "window-projects");
    for (const p of item.projects.map(project).filter(Boolean)) {
      button(projects, id + ":" + p.id, p.name, () => choose(groupId(p)), "project");
    }
  }
  if (first || storyLine) element("span", text, first || storyLine, "story-first");
  if (item.account) accountName(element("span", head, null, "window-account"), item.account, accountColor);
  if (!toggle) return;
  inPlace(toggle, prefix, expanded => {
    if (expanded) {
      paragraphs(element("div", box, null, "opens-body"), rest, "story-paragraph");
    }
    element("span", box, expanded ? "Show less" : "Read more", "whole-story");
  });
  // The invisible button over the row serves the keyboard and presses on the head. The opened text lies
  // above it, so the box takes those presses: on a phone they close the story, on a computer they only read.
  const kept = folded ? "a,button" : "a,button,.opens-body";
  box.onclick = event => { if (!event.target.closest(kept) && getSelection()?.isCollapsed) toggle.click(); };
}

function nowRows(parent, page, prefix, hideGuardian = false, grouped = false) {
  const none = folded ? "No work" : "Nothing is running.";
  if (!page?.items?.length || !known) element("small", parent, known ? none : "Not known");
  let workHeading = false, seenStory = false;
  for (const id of page?.items || []) {
    const item = workById.get(id);
    if (!item) continue;
    if (item.session) {
      windowStory(parent, item, prefix);
      seenStory = true;
      continue;
    }
    const {time, late, accountColor, color, runKind} = display[id];
    if ((grouped || seenStory) && !workHeading) {
      element("h3", parent, "Work", "now-part");
      workHeading = true;
    }
    const tile = element("div", parent, null, "run-inline opens");
    const place = item.task_key ? project(item.project)?.id : null;
    const row = button(tile, prefix + id, null, null, "r short opens-head");
    row.setAttribute("aria-label", [runKindLabel(runKind), itemTitle(item), item.intent, guardian(item.guardian), item.account, time, late].filter(Boolean).join(" · "));
    if (runKind) row.append(runSign(runKind));
    const text = element("span", row, null, "tx");
    element("b", text, itemTitle(item), "opens-title").title = itemTitle(item);
    if (item.intent) element("small", text, item.intent, "run-intent");
    if (!hideGuardian) element("span", row, guardian(item.guardian), "gu");
    accountName(element("span", row, null, "ac"), item.account || "", accountColor);
    element("span", row, time, "tm " + (late ? "late" : ["danger", "low"].includes(color) ? color : "muted"));
    inPlace(row, prefix, expanded => {
      if (!expanded) return;
      inlinePlace = place;
      runPanel(item, element("div", tile, null, "opens-body"));
    });
  }
}

function nowSection(parent, page, focused = false) {
  const running = page?.running ? page.running + " running" : "";
  const first = !!running && (focused || selection === "all");
  const fold = folding(parent, "now", "Now", running || (known ? page?.items?.length || "quiet" : "?"), running ? "running" : "muted", first);
  const card = element("section", fold, null, focused ? "guardian-now" : undefined);
  sectionHeading(card, "Now", running || null);
  return card;
}

function nowGroups(parent, groups, focused = false) {
  const groupKey = id => focused ? "group:" + id.replace(/^project:/, "") : id || "none";
  const cardKey = (id = "") => "card:" + (focused && id.startsWith("project:") ? id.slice(8) : groupKey(id));
  const running = groups.find(group => group.now?.running), openKey = selection + "|now-projects";
  // A computer opens the first project with running work once, and keeps it while the reader reads.
  if (!folded && running && !inlineItems.has(openKey)) inlineItems.set(openKey, cardKey(running.id));
  for (const group of groups) {
    const {id = "", name, now = {}} = group;
    const key = groupKey(id);
    const card = element("div", parent, null, "now-inline opens");
    const head = button(card, cardKey(id), null, null, "now-title opens-head");
    const line = element("span", head, null, "split");
    element("b", line, name, "opens-title " + (id.startsWith("guardian:") ? "guardian" : "project"));
    const late = now.items?.filter(id => display[id]?.late).length;
    const amount = element("small", line);
    if (late) element("span", amount, late + " late !", "low");
    amount.append(!known ? "Not known" : now.running ? now.running + " running" : "nothing running");
    inPlace(head, "now-projects", expanded => {
      if (!expanded) {
        const story = now.items?.map(id => display[id]?.storyLine).find(Boolean);
        const preview = story || now.items?.map(id => {
          const item = workById.get(id);
          return item && (focused ? itemTitle(item) : item.intent);
        }).find(Boolean);
        if (preview) element("small", head, preview, "project-line" + (story && !focused ? "" : " phone-project-line"));
        return;
      }
      const body = element("div", card, null, "opens-body now-group-body");
      const hasStory = now.items?.some(id => workById.get(id)?.session);
      nowRows(body, now, key + "/", focused, true);
      if (hasStory) body.classList.add("with-story");
      if (id) {
        const link = button(body, "open:" + id, null, () => choose(id), "overview-link overview-away");
        element("span", link, "Open " + name);
        element("i", link, "›").setAttribute("aria-hidden", "true");
      }
    });
  }
}

function timeline(parent, label, value, stage, color = stage === "past" ? "done" : stage === "current" ? "running" : "muted") {
  const row = element("li", parent, null, stage === "current" && color === "low" ? "current low" : stage);
  split(row, label, value, color);
  return row;
}

function runPanel(item, parent) {
  const {runKind, badge, badgeColor, model, effort, elapsed, lateBy, taskLabel, taskPlace, taskMilestone} = display[item.uid];
  const panel = element("div", parent, null, "new");
  const head = element("div", panel, null, "task-head");
  const kind = element("span", head);
  if (runKind) kind.append(runSign(runKind));
  kind.append(runKindLabel(runKind));
  element("span", head, item.account, "model run-account");
  const modelLabel = element("span", head, model, "model");
  if (effort) {
    modelLabel.append(" ");
    element("span", modelLabel, effort, "level");
  }
  const guardianName = guardian(item.guardian);
  const by = element("span", head, "given by ", "run-given-by");
  element("span", by, guardianName, "guardian");
  if (item.intent) element("p", panel, item.intent, "purpose");

  const life = element("div", panel, null, "part");
  const running = active(item);
  const expected = item.expected_minutes;
  const role = item.state === "overdue" ? "low" : "running";
  if (running && !item.ended && expected) progress(life, elapsed, expected, role);
  if (item.ended && item.started) element("p", life, "Took " + elapsed + " min", "run-elapsed");
  const line = element("ol", life, null, "run-steps");
  if (item.requested !== item.started) timeline(line, "Given to " + item.account, date(item.requested), "past").classList.add("run-given-step");
  if (item.started || item.ended || running) {
    timeline(line, running ? (item.started ? "Running since" : "Starting") : "Started",
      item.started ? date(item.started) : "Not started", running ? "current" : item.started ? "past" : "", running ? role : item.started ? "done" : "muted");
  }
  if (item.ended) {
    timeline(line, badge, date(item.ended), "past", badgeColor).className = "past " + badgeColor;
    if (item.started) timeline(line, guardianName + " reads the result", "next", "");
    // A listed run is one that its Guardian has not closed yet.
    if (item.notice) element("span", element("p", life, item.notice, "run-notice"), guardianName + " reads this next and asks you if there is something to decide.");
  } else if (running && expected) {
    timeline(line, "Expected end", date(Date.parse(item.started || item.requested) + expected * 60000), "");
  }
  if (lateBy) timeline(line, "Late by", lateBy + " min", "current", "low").classList.add("run-late-step");

  if (taskMilestone) {
    const part = element("div", panel, null, "part");
    const roadmap = data.project?.roadmap;
    const [goalId] = taskMilestone.slice("milestone:".length).split("/");
    const goal = roadmap?.goals?.find(item => item.id === goalId);
    const milestone = (goal ? goal.milestones : roadmap?.milestones)?.find(item => milestoneKey(item) === taskMilestone);
    if (milestone) {
      const id = folded ? taskMilestone : "show:" + item.uid;
      const link = button(part, id, null, () => showMilestone(taskMilestone, data.project.id), "overview-link overview-away milestone-link");
      const label = element("span", link);
      const facts = split(label, "Milestone", taskPlace, "muted");
      facts.classList.add("milestone-kind");
      element("b", label, milestone.title);
      element("i", link, "›").setAttribute("aria-hidden", "true");
    } else element("div", part, taskLabel, "label");
  }

  if (!item.task_key) return;
  const others = work.filter(other => other !== item && other.project === item.project && other.task_key === item.task_key);
  if (!others.length) return;
  const related = element("div", panel, null, "related-runs");
  element("h4", related, "Other runs for this task");
  for (const other of others) split(related, itemTitle(other), display[other.uid].label, display[other.uid].color);
}

const sendingAnswers = new Set(), replacedAnswers = new Map(), changedAnswers = new Set();
let answerNotice, canAnswer;
const questionChanged = "The question has changed. Nothing was sent.";

function needAnswers(parent, need) {
  const row = element("div", parent, null, "answers");
  if (canAnswer && changedAnswers.has(need.id)) {
    element("span", row, questionChanged, "changed").setAttribute("role", "status");
  }
  const reply = sentAnswers?.[need.id];
  if (!need.answers?.length) {
    element("span", row, "Answer in your Guardian's chat or in a channel that takes orders.", "note");
  } else if (reply) {
    const name = guardian(need.guardian);
    row.setAttribute("role", "status");
    element("span", row, "✓ " + reply.answer, "said");
    element("span", row, reply.state !== "new" ? name + " has read it and goes on." : need.chat_closed
      ? "Sent. " + name + " reads it when its window is open again." : "Sent to " + name, "note");
  } else if (!canAnswer) {
    element("span", row, "This token may only read. Answer in your Guardian's chat or in a channel that takes orders.", "note");
  } else if (!sentAnswers) {
    element("span", row, "Legion cannot read your answers right now.", "note");
  } else {
    row.setAttribute("role", "group");
    row.setAttribute("aria-label", need.text);
    need.answers.forEach((answer, number) => {
      const id = "detail:answer:" + need.id + "/" + number;
      button(row, id, answer, () => sendAnswer(need, number), number ? undefined : "first").disabled = sendingAnswers.has(need.id);
    });
  }
}

function redrawChangedAnswers(needs) {
  for (const id of changedAnswers) if (!needs.some(need => need.id === id)) changedAnswers.delete(id);
  for (const [old, seen] of replacedAnswers) {
    const changes = needs.filter(need => need.session === old.session && (!seen.has(need.id) || need.id === old.id));
    const replacement = changes.find(need => need.id === old.id) ?? (changes.length === 1 ? changes[0] : null);
    for (const [list, id] of inlineItems) if (id === "need:" + old.id) {
      if (replacement) inlineItems.set(list, "need:" + replacement.id);
      else inlineItems.delete(list);
    }
    if (replacement) {
      changedAnswers.add(replacement.id);
    } else {
      setNotice(changes.length ? questionChanged : "This question is no longer there. Nothing was sent.");
    }
  }
  replacedAnswers.clear();
}

function sectionHeading(parent, name, amount, role = "quiet") {
  const head = element("h2", parent, name, "section-heading");
  if (amount != null) element("span", head, amount, role);
  return head;
}

function needRow(parent, need, group) {
  const project = projectById(need.project);
  const row = element("div", parent, null, "need-inline opens");
  const head = button(row, "need:" + need.id, null, null, "need-title opens-head");
  element("b", head, need.text, "opens-title");
  const side = element("span", head, null, "overview-side");
  if (project && !group?.path) element("span", side, project.name, "project");
  if (!group || group.path) element("span", side, guardian(need.guardian), "guardian");
  inPlace(head, "needs", expanded => {
    if (!expanded) return;
    const body = element("div", row, null, "need-body opens-body");
    if (project && !group?.path) element("small", body, project.name, "phone-need-project");
    if (need.details) element("p", body, need.details, "why");
    if (need.link) {
      const link = element("a", element("p", body), need.link);
      link.href = need.link;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
    }
    needAnswers(body, need);
    const by = element("div", body, null, "need-by");
    element("span", by, guardian(need.guardian), "guardian");
    by.append(" asked · confirmed " + (display["need:" + need.id]?.age || date(need.confirmed)));
  });
}

const letterAnswer = "To answer, give or delete it, open Inbox in legion.";

function letterAge(letter) {
  const age = display["letter:" + letter.id]?.age || "";
  return age === "yesterday" ? "1 day" : age.replace(/ ago$/, "");
}

function letterWait(letter) {
  const age = letterAge(letter);
  if (!age) return "";
  return age === "just now" ? " · " + age : " · waits " + age;
}

function letterHeading(parent, letter, inInbox = false) {
  element("span", parent, letter.sender || "Unknown sender", "guardian");
  const name = projectById(letter.project)?.name || "Unassigned";
  if (inInbox) element("span", element("span", parent, " → ", "letter-project"), name, "letter-name");
  else parent.append(" → " + name);
}

function letterBody(text, heading) {
  const first = text.split(/\r\n?|\n/, 1)[0];
  return heading && first === heading ? text.slice(first.length).replace(/^[\r\n]+/, "") : text;
}

const letterReads = new Map();
let letterReadAttempt;

function letterText(parent, letter, start) {
  if (letterReadAttempt !== attempt) {
    letterReads.clear();
    letterReadAttempt = attempt;
  }
  if (!letterReads.has(letter.id)) {
    const reading = {pending:true, text:start, problem:""}, opening = attempt;
    letterReads.set(letter.id, reading);
    readLetter(letter.id).then(({text, problem}) => {
      reading.pending = false;
      if (text !== undefined) reading.text = text ? letterBody(text, letter.first_line) : "This letter has no text.";
      reading.problem = problem || "";
      if (opening === attempt) draw();
    });
  }
  const reading = letterReads.get(letter.id);
  if (folded) element("p", parent, reading.text, "letter-text");
  else paragraphs(element("div", parent, null, "letter-text"), reading.text);
  element("p", parent, reading.pending ? "Reading…" : reading.problem, "muted").setAttribute("role", "status");
  if (reading.problem && reading.problem !== "This letter is gone.") {
    button(parent, "retry-letter:" + letter.id, "Try again", () => {
      letterReads.delete(letter.id);
      draw();
      find("letter:" + letter.id)?.focus({preventScroll:true});
    }, "overview-link letter-retry");
  }
}

function letterPage(address) {
  const {letter} = address;
  const {preview:page} = detailBox(view, address.id, letter.first_line || "Letter", element("article", view, null, "letter-page"));
  const written = "Written " + date(letter.saved_at * 1000);
  element("p", page, written + letterWait(letter), "muted");
  if (letter.guardian) element("p", page, "To " + guardian(letter.guardian), "muted");
  letterText(page, letter, letterBody(letter.start ?? "", letter.first_line));
  element("p", page, letterAnswer, "muted");
}

// An unreadable Inbox is shown too: it says so.
const hasInbox = group => !data.letters || lettersFor(group).length > 0;

function inboxSection(parent, group = null) {
  const letters = lettersFor(group);
  const fold = folding(parent, "inbox", "Inbox", letters ? letters.length : "?", "muted");
  const card = element("section", fold, null, "inbox-section");
  if (fold === parent) sectionHeading(card, "Inbox", letters?.length);
  for (const letter of letters || []) {
    const id = "letter:" + letter.id;
    const row = element("div", card, null, "letter-row need-inline opens");
    const head = button(row, id, null, null, "need-title opens-head");
    element("b", head, letter.first_line || "Letter", "opens-title");
    const line = element("small", head, null, "letter-from");
    letterHeading(line, letter, true);
    // A computer lines the ages up in one column, without the words.
    element("span", line, folded ? letterWait(letter) : letterAge(letter), "letter-wait");
    inPlace(head, "letters", open => {
      if (!open) return;
      const body = element("div", row, null, "need-body opens-body");
      const start = letter.start == null ? "The start of this letter is unavailable." : letterBody(letter.start, letter.first_line);
      if (!folded && (letter.more || letter.start == null)) letterText(body, letter, start);
      else if (folded) element("p", body, start, letter.more ? "letter-start" : "letter-text");
      else paragraphs(element("div", body, null, "letter-text"), start);
      if (folded && letter.more) {
        const source = "whole-" + id;
        button(body, source, "Open the whole letter", () => openDetail({id, source, letter}), "overview-link");
      } else element("small", body, "Written " + date(letter.saved_at * 1000, true) + ". " + letterAnswer, "need-by");
    });
  }
  if (!letters?.length) element("div", card, letters ? "No letters need you" : "Not known", "muted");
}

const idle = group => !folded && known && !workFor(group).length;

function overviewNeedsWidget(parent, group) {
  const lines = itemsOf(data.needs, group);
  const needs = lines.filter(need => !need.older);
  const older = lines.filter(need => need.older);
  const own = group && !group.path;
  const letters = lettersFor(group);
  if (!needs.length && !letters?.length && !(own && idle(group))) element("p", parent, own && letters ? "Nothing needs you · no letters" : "Nothing needs you", "calm");
  if (lines.length) {
    const amount = needs.length || null; // Only older lines wait: no "0" in the frame.
    const fold = folding(parent, "needs-you", "Needs you", amount, "owner");
    const card = element("section", fold, null, "ask");
    sectionHeading(card, "Needs you", amount, "owner");
    for (const need of needs) needRow(card, need, group);
    if (older.length) {
      const row = element("div", card, null, "opens older-needs");
      const head = button(row, "older", count(older.length, "older line"), null, "opens-head opens-title muted");
      inPlace(head, "older", open => {
        if (!open) return;
        const body = element("div", row, null, "opens-body");
        for (const need of older) needRow(body, need, group);
      });
    }
  }
  if (folded && own && hasInbox(group)) inboxSection(parent, group);
}

function openWorkPage(id, place) {
  const shelf = place.slice(0, place.indexOf("/goals/") + "/goals".length);
  const overviewKind = id.startsWith("goal:") ? "Goal" : "Milestone";
  choose("project:" + shelf, {id, place, source:id, overviewKind});
}

function showMilestone(id, projectId) {
  const place = projectId + "/goals/" + id;
  if (folded || !projectView?.in_work?.milestones?.some(row => row.id === id)) {
    openWorkPage(id, place);
    return;
  }
  const page = "project:" + projectId;
  inlineItems.set(page + "|milestone", id);
  if (selection === page) draw();
  else choose(page);
  const row = find(id);
  row?.scrollIntoView({block:"nearest", inline:"nearest"});
  row?.parentElement.classList.add("work-shown");
  row?.focus({preventScroll:true});
}

function overviewWorkList(parent, id, name, rows) {
  const key = selection + "|" + id;
  if (!rows?.some(row => row.id === inlineItems.get(key))) inlineItems.delete(key);
  if (!rows?.length) return;
  const card = element("section", folding(parent, id, name, rows.length, "muted", true), null, "in-work");
  sectionHeading(card, name, rows.length);
  for (const item of rows) {
    const row = element("div", card, null, "row opens plan");
    const mark = item.state === "in work" ? " on" : item.state === "waiting" ? " waits" : "";
    const head = button(row, item.id, null, null, "ms opens-head" + mark);
    element("i", head).setAttribute("aria-hidden", "true");
    const text = element("span", head, null, "tx");
    element("b", text, item.title, "opens-title");
    const reason = !folded && id === "goals" && item.waiting;
    const note = reason ? item.note.replace(/^waiting(?= ·|$)/, () => "waiting for " + reason) : item.note;
    if (note) element("small", text, note);
    if (folded) head.onclick = () => openWorkPage(item.id, item.place);
    else inPlace(head, id, open => {
      if (!open) return;
      const body = element("div", row, null, "opens-body");
      if (item.why) element("p", body, item.why);
      if (item.waiting) element("p", body, "Waiting for: " + item.waiting, "low");
      const parts = element("div", body, null, "work-in-parts");
      for (const part of item.parts || []) partRow(parts, false, part);
      const target = item.goal?.id ? item.goal : item;
      const link = button(body, "whole:" + item.id, null, () => openWorkPage(target.id, target.place), "overview-link overview-away");
      const label = element("span", link);
      if (item.goal?.id) {
        element("small", label, "Part of the goal");
        label.append(item.goal.title);
      } else label.textContent = id === "goals" ? "Open the whole goal" : "Open the whole milestone";
      element("i", link, "›").setAttribute("aria-hidden", "true");
    });
  }
}

function columns(projectPage = false) {
  const grid = element("div", view, null, projectPage ? "cols project-cols" : "cols");
  return {left:element("div", grid), right:element("div", grid)};
}

function focusView(group) {
  view.className = "overview";
  if (group.path) {
    const projectDetails = data.project?.id === group.id && projectView;
    pageTitle(group);
    overviewNeedsWidget(view, group);
    workProblems();
    const {left, right} = columns(true);
    const now = overview?.project?.find(entry => entry.id === groupId(group))?.now;
    nowRows(nowSection(left, now), now, "now/");
    if (hasInbox(group)) inboxSection(left, group);
    const inWork = projectDetails?.in_work;
    overviewWorkList(right, "milestone", "Milestones in work", inWork?.milestones);
    overviewWorkList(folded ? view : right, "goals", "Goals in work", inWork?.goals);
    if (!inWork?.milestones?.length && !inWork?.goals?.length) {
      const status = projectDetails?.goals_page?.read_failed ? "Roadmap not available"
        : projectDetails ? "No goal in work" : roadmapStatus(group.id);
      element("p", right, status, "calm");
    }
  } else {
    view.className = "overview guardian-overview";
    const head = pageTitle(group);
    head.classList.add("who");
    if (guardianRepairs.ids?.includes(group.id)) element("div", head, guardianRepairs.detail, "muted");
    overviewNeedsWidget(view, group);
    workProblems();
    const {left, right} = columns();
    if (!folded && hasInbox(group)) inboxSection(left, group);
    const items = workFor(group), quiet = idle(group);
    const windows = items.filter(item => item.session);
    if (windows.length) {
      const card = element("section", folding(left, "windows", "Windows", windows.length, "muted"), null, "windows");
      sectionHeading(card, "Windows", windows.length);
      for (const item of windows) windowStory(card, item, "window/", true);
    } else if (!quiet) element("p", left, known ? "No open window." : "Open windows not known.", "calm");
    else if (!lettersFor(group)?.length && !waiting(group)) element("p", left, "Nothing is running.", "calm");
    const runs = items.filter(item => !item.session);
    if (!quiet) {
      const guardianNow = overview?.guardian?.find(entry => entry.id === groupId(group))?.now;
      const now = nowSection(left, guardianNow, true);
      const groups = [...data.projects, null].flatMap(p => {
        const rows = runs.filter(item => inProject(item, p));
        if (!rows.length) return [];
        return [{id:p ? groupId(p) : "", name:p?.name || "No project", now:{items:rows.map(item => item.uid), running:rows.filter(active).length}}];
      });
      nowGroups(now, groups, true);
      if (!runs.length) element("small", now, known ? "No work" : "Not known");
    }
    accountsAtWork(right, (overview?.accounts || []).filter(entry => entry.guardian === group.id), true);
  }
}

function quotaStatus() {
  const minutes = Math.max(0, Math.floor((Date.now() - Date.parse(quota?.read_at)) / 60000));
  const age = quota?.read_at && (minutes ? "read " + minutes + " min ago" : "read just now");
  return [age, quotaFailed && "Limits read failed."].filter(Boolean).join(" · ") || "Loading…";
}

function quotaCountdown(resetAt, now) {
  const seconds = Math.max(0, (resetAt - now) / 1000);
  const unit = resetUnits.find(unit => seconds >= unit.seconds) ?? resetUnits.at(-1);
  const count = Math.ceil(seconds / unit.seconds);
  return resetCountdown.replace("{count}", count).replace("{unit}", count === 1 ? unit.one : unit.many);
}

function showQuotaCountdown(parent, at) {
  const resetAt = Date.parse(at);
  const countdown = element("span", parent, quotaCountdown(resetAt, Date.now()), "quota-countdown");
  countdown.dataset.resetAt = resetAt;
}

function quotaAccount(parent, account) {
  const icon = element("span", parent, null, "quota-kind " + account.kind);
  icon.title = account.kind;
  icon.setAttribute("role", "img");
  icon.setAttribute("aria-label", account.kind);
  icon.append($("#kind-" + account.kind).content.cloneNode(true));
  element("span", parent, account.name, "account-name");
}

function quotaBlock(parent, subscription, expanded) {
  parent.style.setProperty("--c", subscription.color || "#A9B6C6");
  const name = element("span", parent, null, "an");
  const mark = element("span", name, subscription.heading[0], "mark");
  mark.setAttribute("aria-hidden", "true");
  if (subscription.icon) {
    const image = element("img", mark);
    image.alt = "";
    image.onerror = () => { mark.textContent = subscription.heading[0]; };
    image.src = subscription.icon;
  }
  name.append(subscription.heading);
  const [first, ...others] = subscription.accounts;
  if (expanded) {
    const accounts = element("span", parent, null, "accs");
    for (const account of subscription.accounts) {
      const row = element("span", accounts);
      quotaAccount(element("span", row, null, "nm"), account);
      element("em", row, account.kind, account.kind);
    }
  } else {
    const preview = element("span", parent, null, "first");
    quotaAccount(preview, first);
    if (others.length) element("i", preview, "and " + others.length + " more");
  }
  if (subscription.blocked && (expanded || !subscription.windows.some(window => window.reset_at === subscription.blocked.reset_at))) {
    const blocked = subscription.blocked;
    const when = element("small", parent, null, "quota-when");
    element("span", when, blocked.out, blocked.role);
    when.append(blocked.until + " ");
    showQuotaCountdown(when, blocked.reset_at);
  }
  if (subscription.status) element("small", parent, subscription.status);
  if (subscription.reason) element("small", parent, subscription.reason);
  for (const fact of [...subscription.windows, subscription.paid].filter(Boolean)) {
    const style = fact.role === "low" ? " low" : fact.role === "empty" ? " out" : "";
    const line = element("span", parent, null, "lb" + style);
    element("span", line, fact.label);
    if (fact.percent !== null) {
      const bar = element("u", line);
      element("i", bar).style.width = Math.max(0, Math.min(100, fact.percent)) + "%";
      bar.setAttribute("aria-hidden", "true");
    }
    element(fact.percent === null ? "span" : "b", line, fact.text + (style ? " !" : ""), "quota-value");
    if (fact.reset_at) {
      const when = element("small", line);
      showQuotaCountdown(when, fact.reset_at);
      when.append(" · " + fact.reset);
    } else if (fact.reset_note) {
      element("small", line, fact.reset_note);
    }
  }
}

// The window with the least left, which a closed Limits section names.
function lowestLimit(subscriptions = []) {
  const windows = subscriptions.flatMap(subscription => subscription.windows.map(window => ({...window, name:subscription.name})));
  const lowest = windows.filter(window => window.percent !== null).sort((a, b) => a.percent - b.percent)[0];
  if (!lowest) return [quotaStatus(), "muted"];
  const warning = lowest.role === "low" || lowest.role === "empty";
  return [lowest.name + " " + lowest.text + (warning ? " !" : ""), lowest.role];
}

function drawLimits(place, scroll = place.querySelector(".ab[aria-expanded=true] .accs")?.scrollTop ?? 0) {
  const top = main.scrollTop;
  const focused = place.contains(document.activeElement) && document.activeElement.dataset.id;
  const subscriptions = quota?.subscriptions;
  if (subscriptions && !subscriptions.some(item => "quota:" + item.key === inlineItems.get("all|limits"))) {
    inlineItems.delete("all|limits");
  }
  place.replaceChildren();
  place.hidden = subscriptions?.length === 0 && !quotaFailed;
  if (place.hidden) {
    if (focused) restoreFocus();
    return;
  }
  const fold = folding(place, "limits", "Limits", ...lowestLimit(subscriptions ?? []));
  const card = element("section", fold, null, "limits");
  sectionHeading(card, "Limits");
  element("span", card, quotaStatus(), "quiet quota-status");
  const boxes = element("div", card, null, "lims");
  let opened;
  for (const subscription of subscriptions || []) {
    const cell = element("div", boxes, null, "limit-cell");
    const box = button(cell, "quota:" + subscription.key, null, null, "ab");
    inPlace(box, "limits", expanded => {
      quotaBlock(box, subscription, folded && expanded);
      if (expanded) opened = {box, cell, subscription};
    });
  }
  if (opened) {
    const {box, cell, subscription} = opened;
    if (!folded) {
      // Keep the closed box's space in the grid when the same button grows over it.
      cell.style.minHeight = box.getBoundingClientRect().height + "px";
      cell.classList.add("on");
      box.replaceChildren();
      quotaBlock(box, subscription, true);
    }
    box.querySelector(".accs").scrollTop = scroll;
  }
  if (focused) restoreFocus(find(focused));
  if (folded) main.scrollTop = top;
}

function accountsAtWork(parent, groups, focused = false) {
  const workers = new Set(groups.flatMap(group => (group.workers || []).map(account => account.tool + ":" + account.name)));
  const section = element("section", folding(parent, "accounts", "Accounts at work", known ? workers.size || (focused && groups[0]?.own?.length) || "quiet" : "?", "muted"));
  sectionHeading(section, "Accounts at work");
  for (const group of groups) {
    const card = element("div", section, null, "at");
    const person = data.guardians.find(g => g.id === group.guardian);
    if (!focused || !folded) element("b", card, person ? groupName(person) : group.guardian, folded ? undefined : "guardian");
    for (const account of group.own || []) {
      const row = element("div", card, null, "at-own");
      accountName(element("span", row), account.name, account.color);
      element("span", row, "overseer", "pill guardian");
    }
    for (const account of group.workers || []) {
      const row = element("div", card, null, "at-row");
      accountName(element("span", row), account.name, account.color);
      element("span", row, account.count);
    }
  }
  const said = focused && !folded && known; // The drawing leaves the heading alone over no accounts.
  if (!known || !groups.length && !said) element("small", section, known ? "No work" : "Not known");
  return section;
}

function allWork(accountsScroll) {
  view.className = "overview aw";
  pageTitle();
  overviewNeedsWidget(view, null);
  workProblems();
  if (folded && hasInbox(null)) inboxSection(view);
  const {left, right} = columns();
  if (!folded && hasInbox(null)) inboxSection(left);
  const now = nowSection(left, overview?.now);
  nowGroups(now, overview?.[by] || []);
  if (!known || !work.length) element("small", now, known ? "Nothing is running." : "Not known");
  if (by === "project" && !data.projects.length) element("small", now, "No projects yet. A project appears when a Guardian has read its whole context or works on it.");
  const accountSection = accountsAtWork(right, overview?.accounts || []);
  const groups = by === "project" ? [...data.projects, ...data.guardians] : [...data.guardians, ...data.projects];
  const quiet = groups.filter(group => quietIds.includes(groupId(group))).map(groupName);
  if (known && quiet.length) element("div", accountSection, "Quiet · " + quiet.join(", "), "rest");
  drawLimits(element("div", view, null, "limits-place"), accountsScroll);
}

function workProblems() {
  for (const issue of data.problems) {
    const target = projectById(issue.id)?.name || (issue.id && guardian(issue.id));
    element("div", view, "! " + [target, issue.message, issue.fix].filter(Boolean).join(" · "), "low");
  }
}

function draw(keepInlinePosition = false) {
  let focus = document.activeElement.dataset.id;
  const top = main.scrollTop;
  // A phone holds its first pressable row. A computer holds an opened one, and nothing on a page with none.
  const bounds = keepInlinePosition && (folded || view.classList.contains("overview")) && main.getBoundingClientRect();
  const held = folded ? "button[aria-expanded]" : 'button[aria-expanded="true"]';
  const anchor = bounds && [...view.querySelectorAll(held)].find(node => {
    const y = node.getBoundingClientRect().top;
    return y >= bounds.top && y < bounds.bottom && !node.closest(closedContent);
  });
  const anchorTop = anchor && anchor.getBoundingClientRect().top;
  const beforeLarge = scrollBeforeLarge;
  const previousPreview = view.querySelector(".list-preview");
  const previousFilters = folded ? view.querySelector(".list-filters") : null;
  const filterScroll = previousFilters?.scrollLeft ?? 0;
  const previousFilter = previousFilters?.querySelector('[aria-pressed="true"]')?.dataset.id;
  const accountsScroll = view.querySelector(".limits-place")?.querySelector(".ab[aria-expanded=true] .accs")?.scrollTop ?? 0;
  const fileLayout = previousPreview && activeFile?.scroller === previousPreview ? previousPreview.parentElement : null;
  previewScroll = previousPreview?.scrollTop ?? previewScroll;
  if (folded !== narrow()) {
    menuOpen = false;
    menuOwner = undefined;
    clearInlineSpace();
  }
  folded = narrow();
  if (!folded && addresses[0]?.letter) addresses.length = 0;
  inlinePlace = null;
  firstShown = false;
  const [groupKey, page] = selection.split("/");
  const group = currentOwner(groupKey);
  if (!group && selection !== "all") {
    closeDetail();
    selection = "all";
    focus = selection;
    setNotice("That selection is no longer available. Showing All work.");
  }
  remember();
  drawNavigation();
  const current = nav.querySelector("[aria-current]") || find(groupKey) || find("all");
  for (const child of [...view.children]) if (child !== packSearch && child !== rangeEditor && child !== fileLayout) view.removeChild(child);
  if (page !== "history" || listFilter !== "custom") rangeEditor.hidden = true;
  packSearch.hidden = !group || !(page === "documents" ? documentsPage : page === "artifacts" && artifacts?.owner === groupKey.replace(/^project:/, ""));
  packSearch.placeholder = page === "documents" ? "Find by name" : "Find by name or #tag";
  view.className = "";
  packEmpty = null;
  packRows = [];
  if (addresses[0]?.letter) letterPage(addresses[0]);
  else if (group && page) {
    workProblems();
    pageView(group, page);
  } else if (group) focusView(group);
  else allWork(accountsScroll);
  const filters = folded && view.querySelector(".list-filters");
  if (filters) {
    filters.scrollLeft = filterScroll;
    const selected = find("filter:" + listFilter);
    if (selected && previousFilter !== selected.dataset.id) {
      const offset = selected.offsetLeft - filters.scrollLeft;
      if (offset < 16) filters.scrollLeft += offset - 16;
      else filters.scrollLeft += Math.max(0, offset + selected.offsetWidth + 16 - filters.clientWidth);
    }
  }
  if (!drawDetail(previousPreview)) focus = selection;
  if (focus && !dateInputs.includes(document.activeElement) && (focus !== "pack-search" || packSearch.hidden)) {
    let node = find(focus === "pack-search" ? selection : focus);
    if (!node || node.disabled) {
      if (focus.startsWith("detail:answer:")) node = find("need:" + focus.slice("detail:answer:".length).split("/")[0]);
    }
    if (!node && focus.startsWith("milestone:")) node = find(focus.split(":task:")[0]);
    restoreFocus(node);
  }
  main.scrollTop = beforeLarge && !scrollBeforeLarge ? beforeLarge.main : top;
  const sameRow = anchor && find(anchor.dataset.id);
  if (sameRow && !sameRow.closest(closedContent)) {
    if (folded) keepInlineTitle(sameRow, anchorTop);
    else main.scrollTop += sameRow.getBoundingClientRect().top - anchorTop;
  }
  if (!folded && current && current.dataset.id !== markedPage) {
    markedPage = current.dataset.id;
    current.scrollIntoView({block:"nearest", inline:"nearest"});
  }
}
