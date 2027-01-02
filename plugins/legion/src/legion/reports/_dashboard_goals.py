from dataclasses import dataclass, field
from datetime import date, datetime

from legion.console import (
    Cell,
    Lines,
    ListPiece,
    View,
)
from legion.console._box import Box
from legion.console._box_row import BoxRow
from legion.console._view import Gutter, Piece
from legion.core._strategy_models import Goal, Milestone, Task
from legion.reports._dashboard_artifacts import PacksByItem, pack_links
from legion.reports._dashboard_lists import (
    ListPage,
    ListRow,
    list_empty,
    list_filters,
    write_day,
)
from legion.reports._dashboard_roadmap import (
    NO_MILESTONES,
    ROLES,
    UNKNOWN_HISTORY,
    GoalDisplay,
    ProjectDisplay,
    closing_rows,
    list_badge,
    project_display,
    owner_words,
    task_heading,
)
from legion.services.dashboard._item_detail import roadmap_item, work_key
from legion.services.dashboard._models import ProjectDetails
from legion.services.strategy._read import incomplete_items

FILTERS = {"all": "All", "work": "In work", "paused": "Paused", "planned": "Planned"}
BUCKETS = {"active": "work", "waiting": "work", "paused": "paused", "planned": "planned"}
MARKS = {"work": "◉", "paused": "Ⅱ", "planned": "○"}


@dataclass
class PreviewLine:
    kind: str
    title: str
    state: str = ""
    notes: list[str] = field(default_factory=list)
    id: str = ""
    rail: str = ""
    tone: str = ""
    extra: bool = False
    waiting_note: int | None = None


@dataclass
class WorkPreview:
    id: str
    title: str
    kind: str
    status: str
    description: str
    pause: str
    waiting: str
    lines: list[PreviewLine]
    pack_keys: list[str]


@dataclass
class OverviewWork:
    id: str
    place: str
    title: str
    note: str
    state: str
    why: str
    waiting: str
    parts: list[PreviewLine]
    goal: dict[str, str] = field(default_factory=dict)


def _tally(done: int, total: int, noun: str, *, planned: bool = False) -> str:
    if not total:
        return f"no {noun}s yet"
    return f"{total} {noun}{'' if total == 1 else 's'}" if planned else f"{done} of {total} {noun}{'' if total == 1 else 's'}"


def goals_badge(details: ProjectDetails) -> Cell:
    count = sum(item.status in BUCKETS for item in [*details.roadmap.goals, *details.roadmap.milestones])
    return list_badge(count, details.roadmap.problems)


def goals_page(details: ProjectDetails, project: ProjectDisplay) -> ListPage:
    rows = []
    entries: list[tuple[Goal | Milestone, int, int]] = [(entry.goal, sum(step.stage == "past" for step in entry.timeline), len(entry.timeline)) for entry in project.goals]
    for milestone in details.roadmap.milestones:
        tasks = [task for task in milestone.tasks or [] if task.status != "dropped"]
        entries.append((milestone, sum(task.status == "done" for task in tasks), len(tasks)))
    for item, done, total in entries:
        if not (bucket := BUCKETS.get(item.status)):
            continue
        key = work_key(item)
        group, noun = ("Without a goal", "task") if isinstance(item, Milestone) else ("", "milestone")
        summary = item.pause_note or item.waiting_on or item.description or ""
        tally = _tally(done, total, noun, planned=bucket == "planned")
        if isinstance(item, Goal):
            if not total and details.roadmap.problems:
                tally = "Not known"
            elif details.milestone_history[item.id].problems:
                tally = "Earlier milestones unknown"
        value = "Waiting" if item.status == "waiting" else FILTERS[bucket]
        rows.append(ListRow(key, f"{details.id}/goals/{key}", bucket, item.title, summary.splitlines()[0] if summary else "", value, ("all", bucket), tally, group))
    return ListPage(rows, list_filters(rows, FILTERS), list_badge(len(rows), details.roadmap.problems), incomplete_items(details.roadmap.problems), "No open goals")


def _state_label(item: Goal | Milestone | Task, today: date) -> str:
    if item.status == "active":
        return "in work"
    if item.status != "done" or not item.finished_at:
        return item.status
    try:
        day = datetime.fromisoformat(item.finished_at).astimezone().date()
    except ValueError:
        return "done"
    return "done yesterday" if (today - day).days == 1 else f"done {write_day(day, today)}"


def _task_line(task: Task, today: date) -> PreviewLine:
    notes = [text for text in (task.description, task.pause_note, task.waiting_on, task.result) if text]
    waiting_note = sum(bool(note) for note in (task.description, task.pause_note)) if task.waiting_on else None
    return PreviewLine("task", task.title, _state_label(task, today), notes, work_key(task), tone=task.status, waiting_note=waiting_note)


def overview_work(details: ProjectDetails, project: ProjectDisplay, page: ListPage, today: date) -> dict[str, list[OverviewWork]]:
    shelf = f"{details.id}/goals/"
    goal_labels = {row.id: row.tally for row in page.rows}
    titles = {entry.goal.id: entry.goal.title for entry in project.goals}
    milestone_notes = {row.id: row.notes[0].text.strip() for row in project.milestone.rows if row.id and row.notes}
    if project.milestone.badge and project.milestone.id.startswith("milestone:"):
        milestone_notes[project.milestone.id] = project.milestone.badge.text

    milestones = []
    for milestone, running in details.milestones_in_work:
        key = work_key(milestone)
        related = {}
        if goal_title := titles.get(milestone.goal_id):
            goal_key = f"goal:{milestone.goal_id}"
            related = {"id": goal_key, "place": shelf + goal_key, "title": goal_title}
        parts = []
        for task in milestone.tasks or []:
            if task.status == "dropped":
                continue
            line = _task_line(task, today)
            if task.waiting_on:
                line.notes = [f"Waiting for: {note}" if note == task.waiting_on else note for note in line.notes]
            parts.append(line)
        state = "in work" if running and milestone.status == "planned" else _state_label(milestone, today)
        tally = _tally(sum(part.tone == "done" for part in parts), len(parts), "task")
        note = milestone_notes.get(key, milestone.waiting_on or tally)
        milestones.append(OverviewWork(key, shelf + key, milestone.title, note, state, milestone.description or "", milestone.waiting_on or "", parts, related))

    goals = []
    for entry in project.goals:
        goal = entry.goal
        if goal.id not in details.goals_in_work:
            continue
        key = work_key(goal)
        tally = goal_labels.get(key, "")
        if " of " in tally:
            tally += " done"
        note = " · ".join(filter(None, ("waiting" if goal.status == "waiting" else "", tally)))
        current = {work_key(milestone): milestone for milestone in goal.milestones or []}
        parts = []
        for step in entry.timeline:
            milestone = current.get(step.id)
            state = _state_label(milestone, today) if milestone else "done"
            notes = [milestone.description] if milestone and milestone.description else []
            if milestone and milestone.waiting_on:
                notes.append(f"Waiting for: {milestone.waiting_on}")
            if milestone and milestone.status in ("active", "waiting") and step.total:
                notes.append(_tally(step.done, step.total, "task"))
            parts.append(PreviewLine("milestone", step.label.text, state, notes, step.id, tone=milestone.status if milestone else "done"))
        goals.append(OverviewWork(key, shelf + key, goal.title, note, _state_label(goal, today), goal.description or "", goal.waiting_on or "", parts))
    return {"milestones": milestones, "goals": goals}


def _milestone_lines(milestone: Milestone, target: str, today: date, *, standalone: bool = False, full: bool = False, browser: bool = False) -> list[PreviewLine]:
    in_work = milestone.status in ("active", "waiting")
    if not in_work and not standalone and not full:
        tasks = []
        for task in milestone.tasks or []:
            chosen = work_key(task) == target
            if chosen or browser and task.status != "dropped":
                line = _task_line(task, today)
                line.extra = not chosen
                tasks.append(line)
        return [PreviewLine("heading", "Tasks", extra=True), *tasks] if browser and tasks else tasks
    tasks = [_task_line(task, today) for task in milestone.tasks or [] if task.status != "dropped" or work_key(task) == target]
    lines = [PreviewLine("heading", "Tasks"), *tasks] if tasks or in_work else []
    if not tasks and standalone:
        message = "Its tasks are planned when it starts." if milestone.status == "planned" and not milestone.tasks else "No tasks yet."
        lines.append(PreviewLine("note", message))
    if in_work or full:
        lines.append(PreviewLine("heading", "Closing steps"))
        for row in closing_rows(milestone, show_future=True):
            tone = row.value.text
            lines.append(PreviewLine("closing", row.label.text, "" if tone == "to come" else tone, [note.text for note in row.notes], tone=tone))
    return lines


def milestone_preview(details: ProjectDetails, today: date) -> WorkPreview | None:
    target = details.opened_work
    if not target.startswith("milestone:"):
        return None
    milestone = roadmap_item(details.roadmap, target)
    if not isinstance(milestone, Milestone) or milestone.status == "dropped":
        return None
    tasks = [task for task in milestone.tasks or [] if task.status != "dropped"]
    status = _state_label(milestone, today)
    if tasks:
        status += " · " + _tally(sum(task.status == "done" for task in tasks), len(tasks), "task")
    lines = _milestone_lines(milestone, target, today, full=True)
    keys = [milestone.id, *(f"{milestone.id}/{task.id}" for task in tasks)]
    return WorkPreview(target, milestone.title, "Milestone", status, milestone.description or "", milestone.pause_note or "", milestone.waiting_on or "", lines, keys)


def _goal_lines(entry: GoalDisplay, target: str, today: date, *, browser: bool = False) -> list[PreviewLine]:
    if not entry.timeline:
        return []
    lines = [PreviewLine("heading", "Milestones")]
    milestones = {work_key(item): item for item in entry.goal.milestones or []}
    mark_next = entry.goal.status == "paused"
    for step in entry.timeline:
        milestone = milestones.get(step.id)
        status = milestone.status if milestone else "done"
        tally = _state_label(milestone, today) if milestone else "done"
        if status in ("active", "waiting"):
            tally = _tally(step.done, step.total, "task")
        elif status == "planned" and mark_next:
            tally = "next"
            mark_next = False
        notes = [text for text in (milestone.description, milestone.pause_note, milestone.waiting_on) if text] if milestone else []
        waiting_note = len(notes) - 1 if milestone and milestone.waiting_on else None
        lines.append(PreviewLine("milestone", step.label.text, tally, notes, step.id, tone=status, waiting_note=waiting_note))
        if milestone:
            lines.extend(_milestone_lines(milestone, target, today, browser=browser))
    end = max(index for index, line in enumerate(lines) if line.kind in ("closing", "milestone"))
    for line in lines[1:end]:
        line.rail = "done" if line.kind == "milestone" and line.tone == "done" else "line"
    lines[end].rail = "end"
    rail = ""
    for line in lines:
        if line.extra:
            line.rail = rail
        else:
            rail = line.rail
    return lines


def _finished_preview(details: ProjectDetails, target: str, today: date) -> WorkPreview | None:
    item = roadmap_item(details.roadmap, target)
    if item is None or not item.artifact_ids or item.status not in ("done", "dropped"):
        return None
    kind, _, key = target.partition(":")
    pack_key = key.split("/", 1)[-1]
    lines = [PreviewLine("note", item.result)] if item.result else []
    heading = kind.title()
    if isinstance(item, Task):
        milestone = roadmap_item(details.roadmap, "milestone:" + key.rsplit("/", 1)[0])
        heading = task_heading(item, milestone if isinstance(milestone, Milestone) else None)
    return WorkPreview(target, item.title, heading, _state_label(item, today), item.description or "", "", "", lines, [pack_key])


def goal_preview(details: ProjectDetails, project: ProjectDisplay, today: date, *, browser: bool = False) -> WorkPreview | None:
    target = details.opened_work
    if not target:
        return None
    kind, _, key = target.partition(":")
    goal_id = key.split("/")[0]
    entry = next((entry for entry in project.goals if entry.goal.id == goal_id), None)
    lines: list[PreviewLine] = []
    root: Goal | Milestone | Task
    if entry:
        root = entry.goal
        lines = _goal_lines(entry, target, today, browser=browser)
        history = details.milestone_history[root.id]
        if not lines and details.roadmap.problems:
            lines.append(PreviewLine("note", "Not known"))
        elif history.problems:
            lines.extend([PreviewLine("note", UNKNOWN_HISTORY), *(PreviewLine("note", problem) for problem in history.problems)])
        elif not entry.timeline:
            lines.append(PreviewLine("note", NO_MILESTONES))
        kind = "Goal"
    else:
        milestone_key = "milestone:" + key.rsplit("/", 1)[0] if kind == "task" else target
        standalone = next((item for item in details.roadmap.milestones if work_key(item) == milestone_key and item.status != "dropped"), None)
        if standalone:
            root, kind = standalone, "Milestone without a goal"
            lines = _milestone_lines(standalone, target, today, standalone=True)
        elif task := next((item for item in details.roadmap.tasks if work_key(item) == target), None):
            root, kind = task, task_heading(task)
            if task.result:
                lines.append(PreviewLine("note", task.result))
        else:
            return _finished_preview(details, target, today)
    if target != work_key(root) and not any(line.id == target for line in lines):
        return _finished_preview(details, target, today)
    keys = [work_key(root), *(line.id for line in lines if line.id and not line.extra)]
    pack_keys = [key.partition(":")[2].split("/", 1)[-1] for key in keys]
    return WorkPreview(work_key(root), root.title, kind, _state_label(root, today), root.description or "", root.pause_note or "", root.waiting_on or "", lines, pack_keys)


def _terminal_preview(details: ProjectDetails, preview: WorkPreview, packs: PacksByItem) -> View:
    pieces: list[Piece] = [Lines([Cell(f"{preview.kind} · {preview.status}", role="muted"), *([preview.description] if preview.description else []), ""])]
    for label, text in (("Why it is paused", preview.pause), ("Waiting for", preview.waiting)):
        if text:
            pieces.append(Lines([Cell(label, role="strong"), text]))
    for index, line in enumerate(preview.lines):
        notes = [Cell(note, role="muted") for note in line.notes]
        if line.kind == "heading" or line.kind == "note":
            body = View([Lines([Cell(line.title, role="strong" if line.kind == "heading" else "muted")], compact=True)])
        else:
            milestone = line.kind == "milestone"
            mark = {"done": "●", "active": "◉", "waiting": "◉"}.get(line.tone, "○") if milestone else {"done": "✓", "active": "•", "waiting": "•", "now": "•"}.get(line.tone, "·")
            role = ROLES.get(line.tone, "muted")
            closing = line.kind == "closing"
            title = Cell(f"{line.title:<11}" if closing else line.title)
            label = Cell(parts=[Cell(mark + ("  " if milestone else " "), role=role), title, *(notes if closing else [])], word_limit=not closing, wrap_below=closing)
            body = View([ListPiece([], [[label, Cell(line.state, role=role)]], right_state=True), Lines([] if closing else notes, compact=True)])
        if preview.kind != "Goal" or line.title == "Milestones":
            pieces.extend(body.pieces)
            continue
        stem = Cell({"done": "┃  ", "line": "│  "}.get(line.rail, "   "), role="done" if line.rail == "done" else "line")
        if index + 1 < len(preview.lines) and preview.lines[index + 1].kind == "milestone":
            body = View([*body.pieces, Lines([""], compact=True)])
        if line.kind == "milestone":
            pieces.extend(body.pieces[:1])
            body = View(body.pieces[1:])
        first = Cell("╰──", role="line") if line.rail == "end" and line.kind == "closing" else stem
        pieces.append(Gutter(body, first, stem))
    words = owner_words(details, details.opened_work, quote=True)
    if words.lines:
        pieces.extend([Lines([""]), words])
    linked = {pack["address"]: pack for key in preview.pack_keys for pack in packs.get(key, [])}
    if linked:
        pieces.append(Lines([""]))
    return View([*pieces, *pack_links(list(linked.values()), file_counts=True)], frame_title=preview.title)


def goals_box(details: ProjectDetails, packs: PacksByItem, today: date) -> Box:
    project = project_display(details, packs, terminal=False)
    page = goals_page(details, project)
    preview = goal_preview(details, project, today)
    rows = []
    for row in page.rows:
        role = "running" if row.mark == "work" else "muted"
        detail = _terminal_preview(details, preview, packs) if preview and preview.id == row.id else View([Lines(["Loading…"])], frame_title=row.title)
        rows.append(
            BoxRow(
                Cell(row.title),
                Cell(row.value, role=role),
                [Cell("  " + row.subtitle, role="muted")],
                id=row.id,
                context=row.place,
                mark=Cell(MARKS[row.mark] + " ", role=role),
                tags=row.tags,
                fit_notes=True,
                detail=detail,
                group=row.group,
                note_value=Cell(row.tally, role="muted"),
            )
        )
    empty = list_empty(page.empty, bool(details.roadmap.problems))
    return Box("goals", Cell("Goals"), rows or [BoxRow(Cell(empty, role="muted"))], page.badge, filters=page.filters, read_failed=page.read_failed)
