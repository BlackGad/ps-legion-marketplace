// Overview pages, requests, letters, work and limits.
function widget(parent, id, text, detail, context) {
  const card = element("section", parent);
  const header = element("h2", card);
  const open = opener(header, id, text, detail, undefined, context);
  card.onclick = event => { if (!event.target.closest("button") && getSelection()?.isCollapsed) open.click(); };
  return card;
}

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

function workCard(parent, item) {
  const {label, color, kindNote, kindColor, note, noteColor, age, runKind} = display[item.uid];
  const line = split(parent, itemTitle(item), label, color, true);
  if (runKind) line.firstChild.prepend(runSign(runKind));
  if (item.intent) element("span", parent, item.intent, "reason");
  if (note) element("div", parent, note, noteColor || "reason");
  const meta = element("span", parent, null, "meta");
  if (kindNote) {
    element("span", meta, kindNote, kindColor);
    meta.append(" · ");
  }
  element("i", meta, guardian(item.guardian), "guardian");
  if (item.account) meta.append((meta.childNodes.length ? " · " : "") + item.account);
  if (age) meta.append(" · " + age);
}

function accountDot(parent, color) {
  if (!color) return;
  const dot = element("i", parent);
  dot.style.backgroundColor = color;
  dot.setAttribute("aria-hidden", "true");
}

function storyParagraphs(parent, story) {
  const paragraphs = story.trim().split(/\r?\n(?:[ \t]*\r?\n)+/);
  const [first, ...lines] = paragraphs[0].split(/\r?\n/);
  const lead = element("p", parent, null, "story-paragraph");
  element("strong", lead, first);
  if (lines.length) lead.append("\n" + lines.join("\n"));
  for (const paragraph of paragraphs.slice(1)) element("p", parent, paragraph, "story-paragraph");
}

function windowStory(parent, item, prefix, full = false) {
  const {label, color, storyLine, accountColor, age} = display[item.uid];
  const box = element("div", parent, null, "window-story");
  const top = element("div", box, null, "top");
  const name = guardian(item.guardian);
  const title = itemTitle(item);
  const open = opener(top, prefix + item.uid, null, item.uid, "window-title");
  open.title = name + " · " + title;
  element("span", open, name, "guardian");
  open.append(" · " + title);
  if (!folded && item.account) {
    const account = element("span", top, "runs on ", "window-account");
    accountDot(account, accountColor);
    account.append(item.account);
  }
  const status = element("span", top, null, "window-status");
  if (item.working != null) element("span", status, label, "pill " + (color === "running" ? "wk" : "sb"));
  element("span", status, age);
  const related = full ? item.projects.map(project).filter(Boolean) : [];
  if (related.length) {
    const projects = element(folded ? "span" : "div", folded ? status : box, null, "window-projects");
    for (const p of related) button(projects, prefix + item.uid + ":" + p.id, p.name, () => choose(groupId(p)), "project");
  }
  if (folded) {
    const story = item.story?.trim() || "";
    const line = story.split(/\r?\n/, 1)[0] || storyLine;
    const first = line?.length > 140 ? line.slice(0, 139).trimEnd() + "…" : line;
    const more = story && story !== first;
    inPlace(open, prefix, expanded => {
      if (expanded && more) storyParagraphs(box, story);
      else if (first) element("p", box, first, "story-paragraph");
      if (more) element("span", box, expanded ? "Show less" : "Read more", "whole-story");
    });
    box.onclick = event => { if (!event.target.closest("a,button") && getSelection()?.isCollapsed) open.click(); };
  } else if (full && item.story) storyParagraphs(box, item.story);
  else if (storyLine || item.story) {
    const p = element("p", box, storyLine);
    if (item.story) opener(p, prefix + item.uid + ":story", "Read the whole story", item.uid, "whole-story");
  }
}

function nowRows(parent, page, prefix, compact = page?.compact, hideGuardian = false, grouped = false) {
  if (!page?.items?.length || !known) element("small", parent, known ? "No work" : "Not known");
  let workHeading = false;
  for (const id of page?.items || []) {
    const item = workById.get(id);
    if (!item) continue;
    if (item.session) {
      windowStory(parent, item, prefix);
      continue;
    }
    const {time, late, accountColor, color, runKind} = display[id];
    if (folded && grouped && !workHeading) {
      element("h3", parent, "Work", "now-part");
      workHeading = true;
    }
    const tile = folded ? element("div", parent, null, "run-inline") : parent;
    const place = item.task_key ? project(item.project)?.id : null;
    const row = opener(tile, prefix + id, null, id, compact || folded ? "r short" : "r", place);
    row.setAttribute("aria-label", [runKindLabel(runKind), itemTitle(item), item.intent, guardian(item.guardian), item.account, time, late].filter(Boolean).join(" · "));
    if (runKind) row.append(runSign(runKind));
    const text = element("span", row, null, "tx");
    element("b", text, itemTitle(item)).title = itemTitle(item);
    if (!compact && !folded && item.intent) element("small", text, item.intent).title = item.intent;
    if (!hideGuardian) element("span", row, guardian(item.guardian), "gu");
    const account = element("span", row, null, "ac");
    accountDot(account, accountColor);
    account.append(item.account || "");
    const clock = element("span", row, time, "tm " + (late ? "late" : ["danger", "low"].includes(color) ? color : "muted"));
    if (!folded && !compact && late) element("small", clock, late);
    if (folded) inPlace(row, prefix, expanded => {
      if (!expanded) return;
      inlinePlace = place;
      runPanel(item, tile);
    });
  }
}

function nowSection(parent, page, focused = false) {
  const running = page?.running ? page.running + " running" : "";
  const first = !!running && (focused || selection === "all");
  const fold = focused && !folded ? parent : folding(parent, "now", "Now", running || (known ? page?.items?.length || "quiet" : "?"), running ? "running" : "muted", first);
  const card = element("section", fold, null, focused ? "guardian-now" : undefined);
  const heading = element("h2", card, "Now");
  if (running) element("span", heading, running);
  return card;
}

function nowGroups(parent, groups, compact, focused = false) {
  for (const {id, name, roadmap, now = {}} of groups) {
    const key = focused ? "group:" + id.replace(/^project:/, "") : id || "none";
    if (folded) {
      const card = element("div", parent, null, "now-inline");
      const cardId = "card:" + (focused && id.startsWith("project:") ? id.slice(8) : key);
      const head = button(card, cardId, null, null, "now-title");
      const line = element("span", head, null, "split");
      element("b", line, name);
      const late = now.items?.filter(id => display[id]?.late).length;
      const count = element("small", line);
      if (late) element("span", count, late + " late !", "low");
      count.append(!known ? "Not known" : now.running ? now.running + " running" : "nothing running");
      inPlace(head, "now-projects", expanded => {
        if (!expanded) {
          const preview = now.items?.map(id => {
            const item = workById.get(id);
            return display[id]?.storyLine || (item && (focused ? itemTitle(item) : item.intent));
          }).find(Boolean);
          if (preview) element("small", head, preview, "project-line");
          return;
        }
        nowRows(card, now, key + "/", compact, focused, true);
        if (id) button(card, "open:" + id, "Open " + name, () => choose(id), "overview-link");
      });
      continue;
    }
    const value = now.running ? now.running + " running" : known ? now.items?.length || "quiet" : "?";
    const place = focused ? folding(parent, key, name, value, now.running ? "running" : "muted", !!now.running) : parent;
    const card = element(focused ? "section" : "div", place, null, "pr");
    const title = element("h3", card);
    if (id) button(title, "card:" + (focused ? id.slice("project:".length) : id), name, () => choose(id));
    else title.textContent = name;
    if (roadmap) element("small", card, roadmap);
    nowRows(card, now, key + "/", compact, focused);
  }
}

function timeline(parent, label, value, stage, color = stage === "past" ? "done" : stage === "current" ? "running" : "muted") {
  const row = element("li", parent, null, stage === "current" && color === "low" ? "current low" : stage);
  split(row, label, value, color);
  return row;
}

function workPanel(item) {
  if (!item.session) return runPanel(item);

  title("Conversation", itemTitle(item));
  if (item.intent) element("div", details, item.intent, "reason");
  const {label, color, storyAge, reasons = []} = display[item.uid];
  element("div", details, label, color);
  if (item.story) {
    element("div", details, "Story · " + (storyAge || ""), "label");
    storyParagraphs(element("div", details, null, "conversation-story"), item.story);
  }
  for (const reason of reasons) {
    const group = element("div", details, null, "conversation-reason");
    element("div", group, reason.title, reason.color);
    for (const text of reason.items || []) element("div", group, text, "reason");
  }
  const facts = element("div", details, null, "facts");
  const who = element("div", facts);
  element("small", who, "Guardian", "muted");
  element("span", who, guardian(item.guardian), "guardian");
  const account = element("div", facts);
  element("small", account, "Account", "muted");
  account.append(item.account);
  element("div", details, "Last activity · " + date(item.last_activity), "label");
  element("div", details, item.projects.map(path => project(path)?.name || path).join(", ") || "No project", "project");
}

function runPanel(item, parent = details) {
  const {runKind, badge, badgeColor, model, effort, elapsed, belongsTo, taskLabel, taskMilestone} = display[item.uid];
  const name = itemTitle(item);
  const inline = parent !== details;
  if (!inline) addresses.at(-1).title = name;
  const panel = element("div", parent, null, "new");
  const head = element("div", panel, null, "task-head");
  const kind = element("span", head);
  if (runKind) kind.append(runSign(runKind));
  kind.append(runKindLabel(runKind));
  element("span", head, item.account, "model");
  const modelLabel = element("span", head, model, "model");
  if (effort) {
    modelLabel.append(inline ? " " : ", ");
    element("span", modelLabel, effort, "level");
  }
  if (!inline) {
    element("span", head, badge, "pill " + badgeColor);
    element("h3", panel, name).id = "title";
  }
  if (item.intent) element("p", panel, item.intent, "purpose");

  const life = element("div", panel, null, "part");
  const running = active(item);
  const expected = item.expected_minutes;
  const role = item.state === "overdue" ? "low" : "running";
  if (!folded) {
    const summary = split(life, "Progress");
    const estimate = expected ? expected + " expected" : "No estimate";
    if (item.ended) element("span", summary, "Took " + elapsed + " min · " + estimate, "muted");
    else if (running) {
      const total = element("span", summary, null, "muted");
      element("b", total, elapsed + " min" + (role === "low" ? " !" : ""), role);
      total.append((expected ? " of " : " · ") + estimate);
    }
  }
  if (running && !item.ended) progress(life, elapsed, expected, role);
  const line = element("ol", life);
  if (!inline || item.requested !== item.started) timeline(line, "Given to " + item.account, date(item.requested), "past");
  if (item.started || item.ended || running) {
    timeline(line, running ? (item.started ? "Running since" : "Starting") : "Started",
      item.started ? date(item.started) : "Not started", running ? "current" : item.started ? "past" : "", running ? role : item.started ? "done" : "muted");
  }
  const guardianName = guardian(item.guardian);
  if (item.ended) {
    timeline(line, badge, date(item.ended), "past", badgeColor).className = "past " + badgeColor;
    if (item.started) timeline(line, guardianName + " reads the result", "next", "");
  } else if (running && expected) {
    timeline(line, "Expected end", date(Date.parse(item.started || item.requested) + expected * 60000), "");
  }

  if (!inline) {
    const facts = element("div", panel, null, "facts");
    const who = element("div", facts);
    element("small", who, "Guardian", "muted");
    element("span", who, guardianName, "guardian");
    const belongs = element("div", facts);
    element("small", belongs, "Belongs to", "muted");
    belongs.append(belongsTo);
  }
  if (taskMilestone) {
    const part = element("div", panel, null, "part");
    const roadmap = data.project.roadmap;
    const [goalId] = taskMilestone.slice("milestone:".length).split("/");
    const goal = roadmap.goals.find(item => item.id === goalId);
    const milestone = (goal ? goal.milestones : roadmap.milestones)?.find(item => milestoneKey(item) === taskMilestone);
    if (inline && milestone) {
      const link = opener(part, taskMilestone, null, taskMilestone, "overview-link milestone-link", data.project.id + "/goals/" + taskMilestone);
      const facts = split(link, "Milestone", taskLabel.replace(milestone.title + " · ", ""), "muted");
      facts.classList.add("milestone-kind");
      element("b", link, milestone.title);
    } else {
      element("div", part, taskLabel, "label");
      description(part, milestone?.description);
      for (const task of milestone?.tasks || []) taskRow(part, task, item.task_key.split("/")[1]);
    }
  }
  if (inline || !item.task_key) return;
  const others = work.filter(other => other !== item && other.project === item.project && other.task_key === item.task_key);
  if (others.length) element("div", panel, "Other runs for this task", "label");
  for (const other of others) workCard(element("div", panel, null, "tile"), other);
}

const sendingAnswers = new Set(), replacedAnswers = new Map(), changedAnswers = new Set();
let answerNotice, canAnswer;
const questionChanged = "The question has changed. Nothing was sent.";

function needAnswers(parent, need, inPanel = false) {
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
      const id = (inPanel ? "detail:" : "") + "answer:" + need.id + "/" + number;
      button(row, id, answer, () => sendAnswer(need, number), number ? undefined : "first").disabled = sendingAnswers.has(need.id);
    });
  }
}

function redrawChangedAnswers(needs) {
  for (const id of changedAnswers) if (!needs.some(need => need.id === id)) changedAnswers.delete(id);
  for (const [old, seen] of replacedAnswers) {
    const changes = needs.filter(need => need.session === old.session && (!seen.has(need.id) || need.id === old.id));
    const replacement = changes.find(need => need.id === old.id) ?? (changes.length === 1 ? changes[0] : null);
    const opened = addresses.find(address => address.id === "need:" + old.id);
    for (const [list, id] of inlineItems) if (id === "need:" + old.id) {
      if (replacement) inlineItems.set(list, "need:" + replacement.id);
      else inlineItems.delete(list);
    }
    if (replacement) {
      changedAnswers.add(replacement.id);
      if (opened) opened.id = opened.source = "need:" + replacement.id;
    } else {
      if (opened) closePanel(false);
      setNotice(changes.length ? questionChanged : "This question is no longer there. Nothing was sent.");
    }
  }
  replacedAnswers.clear();
}

function needTile(parent, need, inline = false) {
  if (need.details) element("p", parent, need.details, "why");
  if (need.link) {
    const link = element("a", element("p", parent), need.link);
    link.href = need.link;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
  }
  needAnswers(parent, need, true);
  if (inline) {
    const by = element("div", parent, null, "need-by");
    element("span", by, guardian(need.guardian), "guardian");
    by.append(" asked · confirmed " + (display["need:" + need.id]?.age || date(need.confirmed)));
    return;
  }
  const facts = element("div", parent, null, "facts");
  const who = element("div", facts);
  element("small", who, "Guardian", "muted");
  element("span", who, guardian(need.guardian), "guardian");
  const asked = element("div", facts);
  element("small", asked, "Last confirmed", "muted");
  element("span", asked, display["need:" + need.id]?.age || date(need.confirmed));
}

function letterCount(n) {
  return count(n, "letter") + (n === 1 ? " needs you" : " need you");
}

function inboxPanel(name, letters) {
  title("Inbox" + (name ? " · " + name : ""), letters ? letterCount(letters.length) : "Not known");
  for (const letter of letters || []) {
    const card = element("div", details, null, "inbox-letter");
    const to = letter.guardian ? guardian(letter.guardian) : projectById(letter.project)?.name || "Unassigned";
    element("b", card, (letter.sender || "Unknown sender") + " → " + to, "guardian");
    element("div", card, "Written " + date(letter.saved_at * 1000), "meta");
    element("div", card, letter.reason, "owner");
  }
  element("div", details, "Read, give or delete a letter", "label");
  element("div", details, "In legion, page Inbox", "reason");
}

const letterAnswer = "To answer, give or delete it, open Inbox in legion.";

function letterWait(letter) {
  const age = display["letter:" + letter.id]?.age;
  if (!age || age === "just now") return age ? " · " + age : "";
  return " · waits " + (age === "yesterday" ? "1 day" : age.replace(/ ago$/, ""));
}

function letterHeading(parent, letter) {
  element("span", parent, letter.sender || "Unknown sender", "guardian");
  parent.append(" → " + (projectById(letter.project)?.name || "Unassigned"));
}

function letterBody(text, heading) {
  const first = text.split(/\r\n?|\n/, 1)[0];
  return heading && first === heading ? text.slice(first.length).replace(/^[\r\n]+/, "") : text;
}

function letterPanel(address) {
  const {letter} = address;
  const page = element("article", details, null, "letter-page");
  element("h2", page, letter.first_line || "Letter").id = "title";
  const written = "Written " + date(letter.saved_at * 1000);
  element("p", page, written + letterWait(letter), "muted");
  if (letter.guardian) element("p", page, "To " + guardian(letter.guardian), "muted");
  const body = element("p", page, address.text ?? letterBody(letter.start ?? "", letter.first_line), "letter-text");
  const status = element("p", page, address.text === undefined ? "Reading…" : "", "muted");
  status.setAttribute("role", "status");
  element("p", page, letterAnswer, "muted");
  if (address.text !== undefined) return;
  (address.reading ||= readLetter(letter.id)).then(({text, problem}) => {
    if (text !== undefined) body.textContent = address.text = text ? letterBody(text, letter.first_line) : "This letter has no text.";
    status.textContent = problem || "";
  });
}

function inboxWidget(parent, group = null) {
  const letters = lettersFor(group);
  const fold = folding(parent, "inbox", "Inbox", letters ? letters.length : "?", "muted");
  const card = folded ? element("section", fold) : widget(fold, "inbox", "Inbox");
  if (!folded && letters?.length) element("span", card.querySelector("h2"), letters.length, "owner");
  for (const letter of letters || []) {
    if (folded) {
      const id = "letter:" + letter.id;
      const row = element("div", card, null, "letter-row need-inline");
      const head = button(row, id, null, null, "need-title");
      element("b", head, letter.first_line || "Letter");
      const line = element("small", head);
      letterHeading(line, letter);
      line.append(letterWait(letter));
      inPlace(head, "letters", open => {
        if (!open) return;
        const body = element("div", row, null, "need-body");
        const start = letter.start == null ? "The start of this letter is unavailable." : letterBody(letter.start, letter.first_line);
        element("p", body, start, letter.more ? "letter-start" : null);
        if (letter.more) {
          const source = "whole-" + id;
          button(body, source, "Open the whole letter", () => openDetail({id, source, letter}), "overview-link");
        } else element("small", body, "Written " + date(letter.saved_at * 1000, true) + ". " + letterAnswer, "need-by");
      });
      continue;
    }
    const where = projectById(letter.project);
    const label = group?.path && letter.guardian ? "Letter to " + guardian(letter.guardian) : where ? "Letter in " + where.name : "Letter";
    split(opener(card, "letter:" + letter.id, null, undefined, "row"), label, "needs you", "owner");
  }
  if (!letters?.length) element("div", card, letters ? "No letters need you" : "Not known", "muted");
}

function needsPanel(heading, needs) {
  title("Needs you", heading);
  for (const need of needs) {
    const tile = element("div", details, null, "tile");
    element("h4", tile, need.text);
    const project = projectById(need.project);
    if (project) element("div", tile, project.name, "meta");
    needTile(tile, need);
  }
}

function overviewNeedsWidget(parent, group) {
  const lines = itemsOf(data.needs, group);
  const needs = lines.filter(need => !need.older);
  const older = lines.filter(need => need.older);
  const own = group && !group.path;
  const letters = lettersFor(group);
  const desktopLetters = own && !folded ? letters || [] : [];
  const amount = needs.length + desktopLetters.length;
  if (!amount && !letters?.length) element("p", parent, own && letters ? "Nothing needs you · no letters" : "Nothing needs you", "calm");
  if (amount) {
    const fold = folding(parent, "needs-you", "Needs you", amount, "owner");
    const card = element("section", fold, null, "ask");
    const heading = element("h2", card);
    if (needs.length && !desktopLetters.length) opener(heading, "needs-you", "Needs you");
    else heading.textContent = "Needs you";
    element("span", heading, amount);
    for (const need of needs) {
      const project = (own || !group) && projectById(need.project);
      const id = "need:" + need.id;
      if (folded) {
        const row = element("div", card, null, "need-inline");
        inPlace(button(row, id, need.text, null, "need-title"), "needs", expanded => {
          if (!expanded) return;
          const body = element("div", row, null, "need-body");
          const project = projectById(need.project);
          if (project && !group?.path) element("small", body, project.name);
          needTile(body, need, true);
        });
        continue;
      }
      const row = element("div", card, null, "q ans row");
      const open = opener(row, id);
      element("b", open, need.text);
      if (project) element("small", open, project.name);
      element("span", row, own ? display[id].age : guardian(need.guardian), "gu");
      needAnswers(row, need);
    }
    for (const letter of desktopLetters) {
      const id = "letter:" + letter.id;
      const row = opener(card, id, null, id, "q");
      const text = element("span", row);
      element("b", text, "Letter from " + (letter.sender || "Unknown sender"));
      element("small", text, "Inbox · " + letter.reason);
      element("span", row, display[id].age, "gu");
      element("span", row, "›", "ch").setAttribute("aria-hidden", "true");
    }
  }
  if (own && (!letters || folded && letters.length)) inboxWidget(parent, group);
  if (older.length) {
    const text = count(older.length, "older line");
    opener(parent, "older", text, "older", "row muted");
  }
}

function accountWorkPanel(account, items) {
  title("Account", account);
  for (const p of [...data.projects, null]) {
    const group = items.filter(item => inProject(item, p));
    if (!group.length) continue;
    element("div", details, p?.name || "No project", "label project");
    for (const item of group) workCard(element("div", details, null, "tile"), item);
  }
}

function roadmapOverview(parent, box, goal = false) {
  const fold = folding(parent, goal ? box.id : "milestone", box.title.text, box.badge?.text, "muted");
  if (box.id === "milestones") {
    const card = element("section", fold, null, "in-work");
    element("span", element("h2", card, box.title.text), box.badge.text);
    for (const row of box.rows) {
      const slot = element("div", card, null, "row");
      const item = opener(slot, row.id, null, row.id, row.mark.role === "running" ? "ms on" : "ms", row.context);
      element("i", item).setAttribute("aria-hidden", "true");
      element("b", item, row.label.text);
      for (const note of row.notes || []) element("small", item, note.text.trimStart(), note.role === "low" ? "wait" : "");
    }
    if (box.footer) button(card, "milestones:more", box.footer.label.text, () => choose(box.footer.target), "more");
    return;
  }
  const card = element("section", fold, null, goal ? "goal" : "current-milestone");
  const render = workDetail(box.id);
  const heading = element("h2", card, goal && render ? null : box.title.text);
  if (goal && render) opener(heading, box.id, box.title.text, box.id, undefined, box.context);
  for (const intro of box.intro || []) {
    if (!goal && render && intro.role === "strong") opener(element("h3", card), box.id, intro.text, box.id, undefined, box.context);
    else element(intro.role === "strong" ? "h3" : "small", card, intro.text, intro.role === "low" ? "low" : "");
  }
  if (box.badge?.text && (goal || !folded)) element(goal ? "span" : "small", goal ? heading : card, box.badge.text);
  const line = box.timeline ? element("div", card, null, "line") : element("ul", card);
  if (box.timeline) line.style.gridTemplateColumns = "repeat(" + box.rows.length + ",minmax(0,1fr))";
  for (const row of box.rows) {
    const detail = workDetail(row.id);
    const style = box.timeline ? "m " + (row.stage === "current" ? "now" : row.stage || "future") : row.mark?.text ? "task " + row.mark.fallback : "milestone-note";
    const slot = element(box.timeline ? "div" : "li", line, null, style);
    const summary = style === "milestone-note" && row.value?.text ? row.label.text + " · " + row.value.text : row.label.text;
    const label = detail ? opener(slot, box.id + ":" + row.id, row.label.text, row.id, undefined, row.context)
      : (row.id === "more" || row.id === "more-done") && render ? opener(slot, box.id + ":" + row.id, row.label.text, box.id, undefined, box.context)
      : element("span", slot, summary);
    if (row.mark?.fallback || (box.timeline && row.value?.text)) label.setAttribute("aria-label", row.label.text + " · " + (row.mark?.fallback || row.value.text));
    if (!box.timeline) {
      for (const note of row.notes || []) element("small", slot, note.text.trimStart(), "description " + (note.role || "muted"));
    }
  }
  if (box.footer) {
    const footer = element("div", card, null, "foot");
    button(footer, box.id + ":" + box.footer.id, box.footer.label.text, () => choose(box.footer.target));
  }
}

function overviewWorkList(parent, id, name, rows) {
  if (!rows.length) return;
  const card = element("section", folding(parent, id, name, rows.length, "muted", true), null, "in-work");
  element("h2", card, name);
  for (const {id, place, title, note, active} of rows) {
    const row = opener(element("div", card, null, "row"), id, null, id, active ? "ms on" : "ms", place);
    element("i", row).setAttribute("aria-hidden", "true");
    element("b", row, title);
    if (note) element("small", row, note);
  }
}

function columns() {
  const grid = element("div", view, null, "cols");
  return {left:element("div", grid), right:element("div", grid)};
}

function focusView(group) {
  view.className = "overview";
  if (group.path) {
    const projectDetails = data.project?.id === group.id && projectView;
    element("b", element("header", view), group.name, "project");
    overviewNeedsWidget(view, group);
    workProblems();
    const {left, right} = columns();
    const now = overview?.project?.find(entry => entry.id === groupId(group))?.now;
    nowRows(nowSection(left, now), now, "now/");
    if (!data.letters || lettersFor(group).length) inboxWidget(left, group);
    if (projectDetails) {
      if (folded) {
        const box = projectDetails.milestone;
        const roadmap = data.project.roadmap;
        const active = new Set([...roadmap.milestones, ...roadmap.goals.flatMap(goal => goal.milestones || [])]
          .filter(item => item.status === "active").map(milestoneKey));
        const milestones = box.id === "milestones" ? box.rows.map(row => ({
          id:row.id, place:row.context, title:row.label.text, note:row.notes?.[0]?.text.trim(), active:active.has(row.id),
        })) : box.id.startsWith("milestone:") && box.intro?.length ? [{
          id:box.id, place:box.context, title:box.intro[0].text, note:box.badge?.text, active:active.has(box.id),
        }] : [];
        overviewWorkList(right, "milestone", "Milestones in work", milestones);
        const goals = projectDetails.goals_page.rows.filter(row => row.id.startsWith("goal:") && row.mark === "work");
        overviewWorkList(view, "goals", "Goals in work", goals.map(row => {
          const tally = /^\d+ of \d+/.test(row.tally) ? row.tally + " done" : row.tally;
          return {id:row.id, place:row.place, title:row.title, note:[row.value === "Waiting" && "waiting", tally].filter(Boolean).join(" · "),
            active:row.value !== "Waiting"};
        }));
      } else {
        roadmapOverview(right, projectDetails.milestone);
        for (const box of projectDetails.top) roadmapOverview(view, box, true);
      }
    } else {
      const status = roadmapStatus(group.id);
      for (const [parent, id, name] of [[right, "milestone", "Milestone in work"], [view, "goal", "Goal"]]) {
        const card = element("section", folding(parent, id, name, status, "muted"));
        element("h2", card, name);
        element("small", card, status);
      }
    }
  } else {
    view.className = "overview guardian-overview";
    const head = element("header", view, null, "who");
    element("h1", head, group.name, "guardian");
    if (guardianRepairs.ids?.includes(group.id)) element("div", head, guardianRepairs.detail, "muted");
    overviewNeedsWidget(view, group);
    workProblems();
    const {left, right} = columns();
    const items = workFor(group);
    const windows = items.filter(item => item.session);
    if (windows.length) {
      const card = element("section", folding(left, "windows", "Windows", windows.length, "muted"), null, "windows");
      element("span", element("h2", card, "Windows"), windows.length);
      for (const item of windows) windowStory(card, item, "window/", true);
    } else element("p", left, known ? "No open window." : "Open windows not known.", "calm");
    const runs = items.filter(item => !item.session);
    const guardianNow = overview?.guardian?.find(entry => entry.id === groupId(group))?.now;
    const now = nowSection(left, guardianNow, true);
    const groups = [...data.projects, null].flatMap(p => {
      const rows = runs.filter(item => inProject(item, p));
      if (!rows.length) return [];
      return [{id:p ? groupId(p) : "", name:p?.name || "No project", roadmap:p && heading(p), now:{items:rows.map(item => item.uid), running:rows.filter(active).length}}];
    });
    nowGroups(now, groups, guardianNow?.compact || false, true);
    if (!runs.length) element("small", now, known ? "No work" : "Not known");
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

function limitsPanel() {
  title("Limits", "What is left on each subscription");
  const limits = element("div", details, null, "limits");
  element("small", limits, quotaStatus(), "quota-status");
  for (const subscription of quota?.subscriptions || []) quotaBlock(element("div", limits, null, "ab"), subscription, true);
}

let openQuota = null;
function toggleQuota(id) {
  const focus = id || openQuota;
  openQuota = openQuota === id ? null : id;
  drawLimits(view.querySelector(".limits-place"), 0);
  const button = find(focus);
  button?.focus({preventScroll:true});
  if (openQuota) button?.scrollIntoView({block:"nearest", inline:"nearest"});
}

document.addEventListener("click", event => {
  if (!folded && openQuota && !event.target.closest(".limit-cell")) toggleQuota(null);
}, true);

function drawLimits(place, accountsScroll = place.querySelector(".pop .accs")?.scrollTop ?? 0) {
  const top = main.scrollTop;
  const focused = place.contains(document.activeElement) && document.activeElement.dataset.id;
  const subscriptions = quota?.subscriptions;
  if (subscriptions && !subscriptions.some(item => "quota:" + item.key === openQuota)) openQuota = null;
  place.replaceChildren();
  place.hidden = subscriptions?.length === 0 && !quotaFailed;
  if (place.hidden) {
    if (focused) restoreFocus();
    return;
  }
  const fold = folding(place, "limits", "Limits", ...lowestLimit(subscriptions ?? []));
  const card = element("section", fold, null, "limits");
  const heading = element("h2", card);
  opener(heading, "limits", "Limits");
  element("span", fold === place ? heading : card, quotaStatus(), "quiet quota-status");
  const boxes = element("div", card, null, "lims");
  for (const subscription of subscriptions || []) {
    const cell = element("div", boxes, null, "limit-cell");
    const id = "quota:" + subscription.key;
    const closed = button(cell, id, null, () => toggleQuota(id), "ab");
    if (folded) {
      inPlace(closed, "limits", expanded => quotaBlock(closed, subscription, expanded));
      continue;
    }
    closed.setAttribute("aria-expanded", "false");
    quotaBlock(closed, subscription, false);
    if (openQuota === id) {
      delete closed.dataset.id;
      const opened = button(element("div", cell, null, "pop"), id, null, () => toggleQuota(id), "ab");
      opened.setAttribute("aria-expanded", "true");
      quotaBlock(opened, subscription, true);
      element("span", opened.querySelector(".an"), "Close", "quota-close");
      opened.querySelector(".accs").scrollTop = accountsScroll;
    }
  }
  if (focused) restoreFocus(find(focused));
  if (folded) main.scrollTop = top;
}

function runsOn(parent, accounts) {
  if (!accounts?.length) return;
  const own = element("small", parent, "runs on ", "window-account");
  for (const [index, account] of accounts.entries()) {
    if (index) own.append(" · ");
    const name = element("span", own);
    accountDot(name, account.color);
    name.append(account.name);
  }
}

function accountsAtWork(parent, groups, focused = false) {
  const workers = new Set(groups.flatMap(group => (group.workers || []).map(account => account.tool + ":" + account.name)));
  const section = element("section", folding(parent, "accounts", "Accounts at work", known ? workers.size || (focused && groups[0]?.own?.length) || "quiet" : "?", "muted"));
  element("h2", section, "Accounts at work");
  for (const group of groups) {
    const card = element("div", section, null, "at");
    const person = data.guardians.find(g => g.id === group.guardian);
    if (!focused) {
      element("b", card, person ? groupName(person) : group.guardian);
      if (!folded) runsOn(card, group.own);
    }
    if (focused || folded) for (const account of group.own || []) {
      const row = element("div", card, null, "at-own");
      const name = element("span", row);
      accountDot(name, account.color);
      name.append(account.name);
      element("span", row, "overseer", "pill guardian");
    }
    for (const account of group.workers || []) {
      const row = opener(card, "account:" + group.guardian + ":" + account.tool + ":" + account.name, null, undefined, "at-row");
      const name = element("span", row);
      accountDot(name, account.color);
      name.append(account.name);
      element("span", row, account.count);
    }
  }
  if (!known || !groups.length) element("small", section, known ? "No work" : "Not known");
  return section;
}

function allWork(accountsScroll) {
  view.className = "overview aw";
  element("h1", view, "All work");
  overviewNeedsWidget(view, null);
  workProblems();
  if (!data.letters || data.letters.length) inboxWidget(view);
  const limits = element("div", view, null, "limits-place");
  const {left, right} = columns();
  const now = nowSection(left, overview?.now);
  nowGroups(now, overview?.[by] || [], overview?.now?.compact || false);
  if (!known || !work.length) element("small", now, known ? "Nothing is running." : "Not known");
  if (by === "project" && !data.projects.length) element("small", now, "No projects yet. A project appears when a Guardian has read its whole context or works on it.");
  const accountSection = accountsAtWork(right, overview?.accounts || []);
  const groups = by === "project" ? [...data.projects, ...data.guardians] : [...data.guardians, ...data.projects];
  const quiet = groups.filter(group => quietIds.includes(groupId(group))).map(groupName);
  if (known && quiet.length) element("div", accountSection, "Quiet · " + quiet.join(", "), "rest");
  if (folded) view.append(limits);
  drawLimits(limits, accountsScroll);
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
  const bounds = keepInlinePosition && folded && main.getBoundingClientRect();
  const anchor = bounds && [...view.querySelectorAll("button[aria-expanded]")].find(node => {
    const y = node.getBoundingClientRect().top;
    return y >= bounds.top && y < bounds.bottom && !node.closest(closedContent);
  });
  const anchorTop = anchor && anchor.getBoundingClientRect().top;
  const beforeLarge = scrollBeforeLarge;
  const previousPreview = view.querySelector(".list-preview");
  const previousFilters = folded ? view.querySelector(".list-filters") : null;
  const filterScroll = previousFilters?.scrollLeft ?? 0;
  const previousFilter = previousFilters?.querySelector('[aria-pressed="true"]')?.dataset.id;
  const accountsScroll = view.querySelector(".limits-place")?.querySelector(".pop .accs")?.scrollTop ?? 0;
  const fileLayout = previousPreview && activeFile?.scroller === previousPreview ? previousPreview.parentElement : null;
  previewScroll = previousPreview?.scrollTop ?? previewScroll;
  if (folded !== narrow()) {
    menuOpen = false;
    clearInlineSpace();
  }
  folded = narrow();
  inlinePlace = null;
  firstShown = false;
  const [groupKey, page] = selection.split("/");
  const group = currentOwner(groupKey);
  if (!group && selection !== "all") {
    closePanel();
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
  if (group && page) {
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
  if (!drawPanel(previousPreview)) focus = selection;
  if (focus && !dateInputs.includes(document.activeElement) && (focus !== "pack-search" || packSearch.hidden)) {
    let node = find(focus === "pack-search" ? selection : focus);
    if (!node || node.disabled) {
      if (focus.startsWith("answer:")) node = find("need:" + focus.slice("answer:".length).split("/")[0]);
      if (focus.startsWith("detail:answer:")) node = folded && !panel.open ? find("need:" + focus.slice("detail:answer:".length).split("/")[0]) : $("#close");
    }
    if (!node && focus.startsWith("milestone:")) node = find(focus.split(":task:")[0]);
    restoreFocus(node);
  }
  main.scrollTop = beforeLarge && !scrollBeforeLarge ? beforeLarge.main : top;
  const sameRow = anchor && find(anchor.dataset.id);
  if (sameRow && !sameRow.closest(closedContent)) keepInlineTitle(sameRow, anchorTop);
  if (!folded && current && current.dataset.id !== markedPage) {
    markedPage = current.dataset.id;
    current.scrollIntoView({block:"nearest", inline:"nearest"});
  }
}
