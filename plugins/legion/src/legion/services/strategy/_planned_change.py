# Plans one write: checks the request against the stored items and lists the files to write, create, move and remove.
# Nothing on disk changes here.
#
# Closed items leave one history row (the format is described in _read.py) and their files.

import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, ValidationError

from legion.core._run import run_command
from legion.core._strategy_models import TaskNumber
from legion.services.strategy import _activity
from legion.services.strategy._places import (
    MODELS,
    STALE,
    check_id,
    check_parents,
    history_link,
    invalid_text,
    new_id,
    open_ids,
    place_of,
    read_order,
    refuse_links,
    source_place,
    stored,
    tasks_of,
    text_value,
)
from legion.services.strategy._publishing import GIT_SECONDS
from legion.services.strategy._read import StrategyError, task_key
from legion.services.strategy._write_inputs import CLOSABLE, DERIVED, FIXED, MOVES, Group, Target
from legion.services.strategy._write_models import Change, Outcome, Place


class RevisionChangedError(StrategyError):
    def __init__(self, place: Place, message: str = STALE) -> None:
        super().__init__(message)
        self.file = place.file.relative_to(place.state).as_posix()


def _dict(model: BaseModel) -> dict[str, object]:
    return model.model_dump(mode="json", by_alias=True, exclude_none=True, exclude={"milestones", "milestone_order", "tasks", "task_order", "queue"})


def _bytes(data: dict[str, object]) -> bytes:
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _parse(kind: str, raw: dict[str, object], **replace: Any) -> Any:
    data = {key: value for key, value in raw.items() if key not in DERIVED}
    for key, value in replace.items():
        if value is None:
            data.pop(key, None)
        else:
            data[key] = value
    try:
        return MODELS[kind].model_validate(data)
    except ValidationError as error:
        raise StrategyError(invalid_text(error)) from None


def _row(cells: list[str]) -> str:
    safe = [cell.replace("\\", "\\\\").replace("|", "\\|").replace("\r", " ").replace("\n", " ") for cell in cells]
    return "| " + " | ".join(safe) + " |\n"


def _add_history(state: Path, change: Change, prefix: str, cells: list[str], now: datetime) -> None:
    path = state / "history" / f"{prefix}-{now.year}.md"
    header = (
        "| id | title | date | outcome | why |\n| --- | --- | --- | --- | --- |\n"
        if prefix == "backlog"
        else "| id | kind | title | parent | date | outcome | why | link |\n| --- | --- | --- | --- | --- | --- | --- | --- |\n"
    )
    if not path.is_file():
        change.created.add(path)
    existing = change.writes.get(path) or (path.read_bytes() if path.is_file() else header.encode("utf-8"))
    change.writes[path] = existing + _row(cells).encode("utf-8")


def _without(change: Change, place: Place, order: list[str]) -> None:
    if place.id in order:
        change.writes[place.order] = _bytes_list([entry for entry in order if entry != place.id])


def _bytes_list(order: list[str]) -> bytes:
    return (json.dumps(order, indent=2) + "\n").encode("utf-8")


# Builds a planned (or open) item, and for a task its place in the plan order.
def _create(state: Path, kind: str, fields: dict[str, object], target: Target, change: Change, from_backlog: Optional[str] = None) -> tuple[Place, dict[str, object]]:
    check_parents(state, kind, target.goal_id, target.milestone_id)
    probe = place_of(state, kind, "1" if kind == "task" else "20260101-000000-0000", target.goal_id, target.milestone_id)
    if kind == "task":
        number = check_id(TaskNumber, target.number, "number")
        place = place_of(state, kind, number, target.goal_id, target.milestone_id)
        if place.file.exists():
            raise StrategyError(f"task {number} already exists")
    else:
        place = Place(state, kind, probe.goal, id=new_id(probe.collection, ".md" if kind == "backlog" else ""))
    data: dict[str, object] = {**fields, "id": place.id, "status": "open" if kind == "backlog" else "planned", "revision": 1}
    if kind in ("milestone", "task"):
        data["goalId"] = target.goal_id
    if kind == "task":
        data["milestoneId"] = target.milestone_id
    if from_backlog:
        data["fromBacklog"] = from_backlog
    model = _parse(kind, data)
    created = _dict(model)
    change.writes[place.file] = _bytes(created)
    change.created.add(place.file)
    if kind == "task":
        if not place.order.is_file():
            change.created.add(place.order)
        order = read_order(place.order)
        later = next((index for index, entry in enumerate(order) if task_key(entry) > task_key(place.id)), len(order))
        change.writes[place.order] = _bytes_list([*order[:later], place.id, *order[later:]])
    return place, created


def _add(state: Path, group: str, kind: str, raw: dict[str, object], target: Target, intent: str, why: Optional[str]) -> Outcome:
    change = Change()
    place, created = _create(state, kind, raw, target, change)
    if (companion := place.companion) is not None:
        quote = "\n".join(f"> {line}" if line else ">" for line in intent.splitlines())
        reason = text_value(created.get("reason")) if kind == "backlog" else why
        text = f"{quote}\n\n{reason.strip()}\n" if reason and reason.strip() else f"{quote}\n"
        change.companions[companion] = text.encode("utf-8")
    return Outcome({"item": created}, f'{group}: add "{created["title"]}"', change=change)


def _set(place: Place, group: str, raw: dict[str, object], old: Any) -> Outcome:
    before = _dict(old)
    problems = _echo_problems(raw, before, raw.keys() & FIXED, "set")
    after = before
    try:
        after = _dict(_parse(place.kind, {**before, **{key: value for key, value in raw.items() if key not in FIXED}}))
    except StrategyError as error:
        problems.append(str(error))
    if problems:
        raise StrategyError("\n".join(problems))
    if {**before, "revision": 0} == {**after, "revision": 0}:
        return Outcome({"skip": "already done", "item": before})
    after["revision"] = old.revision + 1
    change = Change(writes={place.file: _bytes(after)})
    return Outcome({"item": after}, f'{group}: set "{after["title"]}"', change=change)


def _remove(state: Path, place: Place, change: Change) -> None:
    # A companion the agent never wrote does not exist, and Git would reject it as a pathspec.
    owned = [path for path in place.owned if path.exists()]
    for path in owned:
        refuse_links(state, path)
    change.removes.extend(owned)
    _without(change, place, read_order(place.order))


def _task_drop_reason(place: Place) -> str:
    # The task number and milestone ID survive a change of goal. An add or close
    # marks the boundary if the same task number has been used before.
    pattern = f":(glob)goals/*/milestones/{place.milestone}/tasks/{place.id}.json"
    args = ["-C", str(place.state), "log", "-1", "--format=%s%n%b", "--extended-regexp", '--grep=^goals: (add|drop|close) "', "--", pattern]
    result = run_command("git", args, timeout=GIT_SECONDS)
    if result.exit_code:
        raise StrategyError("task drop reason could not be read from Git")
    subject, _, body = result.output.partition("\n")
    if not subject.startswith('goals: drop "'):
        return ""
    return re.sub(rf"(?:\A|\n\n){_activity.TRAILER_LINE}\Z", "", body.strip()).strip()


def _archive(state: Path, place: Place, old: Any, outcome: str, why: str, link: str, change: Change) -> None:
    now = datetime.now(UTC)
    date = now.date().isoformat()
    if place.kind == "backlog":
        _add_history(state, change, "backlog", [old.id, old.title, date, outcome, why], now)
    else:
        parent = "-"
        if place.kind == "task":
            parent = stored(place_of(state, "milestone", place.milestone, place.goal), missing=f"item {place.milestone} not found").title
        elif place.kind == "milestone":
            parent = stored(place_of(state, "goal", place.goal), missing=f"item {place.goal} not found").title
            for task_place, task in tasks_of(place):
                if task.status == "dropped":
                    reason = _task_drop_reason(task_place) or why
                    _add_history(state, change, "goals", [task.id, "task", task.title, old.title, date, "dropped", reason, "-"], now)
        _add_history(state, change, "goals", [old.id, place.kind, old.title, parent, date, outcome, why, link], now)
    _remove(state, place, change)


def _check_children(place: Place, old: Any) -> None:
    folder = place.folder / "milestones"
    if place.kind == "goal" and folder.is_dir() and any(child.is_dir() for child in folder.iterdir()):
        raise StrategyError(f"goal {old.title} has unclosed milestones; close or drop them first")


def _finished_milestone(state: Path, goal: str, name: str) -> None:
    place = place_of(state, "milestone", name, goal)
    milestone = stored(place, missing=f"milestone {name} has no milestone.json")
    if milestone.id != name or milestone.goal_id != goal:
        raise StrategyError(f"milestone {name} does not belong in goal {goal}")
    if milestone.status not in ("done", "dropped"):
        raise StrategyError(f"milestone {milestone.title} is unfinished; finish or drop it first")
    _finished_tasks(place)


def _finished_tasks(milestone: Place) -> None:
    tasks = Place(milestone.state, "task", milestone.goal, milestone.id)
    refuse_links(milestone.state, tasks.collection)
    if not tasks.collection.exists():
        return
    if not tasks.collection.is_dir():
        raise StrategyError(f"milestone {milestone.id}: tasks is not a folder")
    try:
        with os.scandir(tasks.collection) as entries:
            paths = sorted(Path(entry.path) for entry in entries)
    except OSError:
        raise StrategyError(f"milestone {milestone.id}: could not list tasks") from None
    for path in paths:
        if not path.match("*.json") or path.name == "order.json":
            continue
        place = place_of(milestone.state, "task", path.stem, milestone.goal, milestone.id)
        task = stored(place)
        if task.id != path.stem or task.goal_id != milestone.goal or task.milestone_id != milestone.id:
            raise StrategyError(f"task {path.stem} does not belong in milestone {milestone.id}")
        if task.status not in ("done", "dropped"):
            raise StrategyError(f"task {task.title} is unfinished; finish or drop it first")


def _check_finished_children(place: Place) -> None:
    # Planned work goes straight to done only when nothing under it, at any depth, is unfinished.
    if place.kind == "milestone":
        _finished_tasks(place)
    elif place.kind == "goal":
        milestones = Place(place.state, "milestone", place.id)
        refuse_links(place.state, milestones.collection)
        if milestones.collection.exists() and not milestones.collection.is_dir():
            raise StrategyError(f"goal {place.id}: milestones is not a folder")
        if milestones.collection.is_dir():
            for child in sorted(milestones.collection.iterdir()):
                if child.is_dir():
                    _finished_milestone(place.state, place.id, child.name)


def _move_milestone(place: Place, goal_id: str, change: Change) -> Place:
    state = place.state
    check_parents(state, "milestone", goal_id, None)
    destination = place_of(state, "milestone", place.id, goal_id)
    refuse_links(state, destination.folder)
    if destination.folder.exists():
        raise StrategyError(f"milestone {place.id} already exists in goal {goal_id}")
    for task_place, task in tasks_of(place):
        updated = {**_dict(task), "goalId": goal_id, "revision": task.revision + 1}
        change.writes[destination.folder / task_place.file.relative_to(place.folder)] = _bytes(updated)
    _without(change, place, read_order(place.order))
    change.move = (place.folder, destination.folder)
    return destination


def _echo_problems(raw: dict[str, object], before: dict[str, object], fields: set[str], action: str) -> list[str]:
    return [f"item.{name} cannot be changed by {action}; send its read value or omit it" for name in sorted(fields) if raw[name] != before.get(name)]


def _move_status_problem(kind: str, old_status: str, desired: object) -> str | None:
    allowed = MOVES[kind].get(old_status, [])
    if desired in allowed:
        return None
    hint = f"send item.status as {', '.join(allowed)}" if allowed else "close this item if it is ready to archive"
    return f"cannot move {kind} from {old_status} to {desired}; {hint}"


def _move(place: Place, group: str, raw: dict[str, object], why: Optional[str], target: Target, old: Any) -> Outcome:
    state, kind = place.state, place.kind
    desired = raw.get("status", old.status)
    update_waiting = desired == "waiting" and "waitingOn" in raw
    changing = {"status", "waitingOn"} if update_waiting else {"status"}
    problems = _echo_problems(raw, _dict(old), raw.keys() - changing, "move")
    goal_id = target.goal_id if kind == "milestone" and target.goal_id != place.goal else None
    keeping_status = desired == old.status and ((kind == "milestone" and target.goal_id is not None) or update_waiting)
    if not keeping_status and (problem := _move_status_problem(kind, old.status, desired)):
        problems.append(problem)
    if desired == "waiting" and (desired != old.status or update_waiting):
        reason = text_value(raw.get("waitingOn"))
        if not (reason and reason.strip()):
            problems.append("waitingOn is required while waiting; send the reason in item.waitingOn")
    if problems:
        raise StrategyError("\n".join(problems))
    if kind != "backlog" and old.status == "planned" and desired == "done":
        if goal_id not in (None, place.goal):
            raise StrategyError("a milestone cannot move to another goal and finish in the same write")
        _check_finished_children(place)
    change = Change()
    if goal_id in (None, place.goal) and desired == old.status and (not update_waiting or raw["waitingOn"] == old.waiting_on):
        return Outcome({"skip": "already done", "item": _dict(old)})
    if desired == "dropped" and kind in ("goal", "milestone"):
        if goal_id is not None:
            raise StrategyError("a milestone cannot move to another goal and drop in the same write")
        _check_children(place, old)
        _archive(state, place, old, "dropped", why or "", "-", change)
        return Outcome({"id": old.id, "outcome": "dropped"}, f'{group}: drop "{old.title}"', change=change)
    data = {**_dict(old), "status": desired, "revision": old.revision + 1}
    if desired == "waiting":
        if desired != old.status or update_waiting:
            data["waitingOn"] = raw.get("waitingOn")
    else:
        data.pop("waitingOn", None)
    if kind == "milestone" and desired == "done":
        data.pop("stage", None)
    new = _parse(kind, data)
    updated = _dict(new)
    if goal_id is not None and goal_id != place.goal:
        place = _move_milestone(place, goal_id, change)
        updated["goalId"] = goal_id
    change.writes[place.file] = _bytes(updated)
    verb = "drop" if desired == "dropped" else "move"
    return Outcome({"item": updated}, f'{group}: {verb} "{old.title}"', why=why or "" if desired == "dropped" else "", change=change)


def _close(place: Place, group: str, why: str, history_file: Optional[str], old: Any, problems: list[str]) -> Outcome:
    state, kind = place.state, place.kind
    if kind != "backlog" and old.status not in CLOSABLE:
        problems.append(f"cannot move {kind} from {old.status} to closed; finish or drop it first")
    link = "-"
    if kind in ("goal", "milestone"):
        try:
            link = history_link(state, history_file)
        except StrategyError as error:
            problems.append(str(error))
    if problems:
        raise StrategyError("\n".join(problems))
    _check_children(place, old)
    change = Change()
    outcome = "removed" if kind == "backlog" else old.status
    _archive(state, place, old, outcome, why, link, change)
    return Outcome({"id": old.id, "outcome": outcome}, f'{group}: close "{old.title}"', change=change)


def _reorder(state: Path, group: str, kind: str, target: Target) -> Outcome:
    check_parents(state, kind, target.goal_id, target.milestone_id)
    place = place_of(state, kind, "1" if kind == "task" else "20260101-000000-0000", target.goal_id, target.milestone_id)
    order = target.order or []
    names = {"goal": "goals", "milestone": "milestones", "task": "tasks", "backlog": "backlog"}
    resident = open_ids(place)
    if len(set(order)) < len(order) or not set(order) <= set(resident) or (kind == "task" and set(order) != set(resident)):
        raise StrategyError(f"invalid order for {names[kind]}")
    if order == read_order(place.order):
        return Outcome({"skip": "already done", "order": order})
    if kind == "goal":
        title = "Goals"
    elif kind == "backlog":
        title = "Backlog"
    else:
        title = stored(place_of(state, "goal" if kind == "milestone" else "milestone", target.goal_id if kind == "milestone" else target.milestone_id, target.goal_id)).title
    created = set() if place.order.is_file() else {place.order}
    return Outcome({"order": order}, f'{group}: reorder "{title}"', change=Change(writes={place.order: _bytes_list(order)}, created=created))


def _pick_up(place: Place, why: Optional[str], target: Target, old: Any) -> Outcome:
    state = place.state
    assert target.kind is not None
    fields: dict[str, object] = {"title": target.title or old.title}
    if target.kind != "task" and old.external is not None:
        fields["external"] = _dict(old)["external"]
    change = Change()
    destination, created = _create(state, target.kind, fields, target, change, from_backlog=old.id)
    if (companion := destination.companion) is not None:
        source = place.companion
        assert source is not None
        refuse_links(state, source)
        try:
            change.companions[companion] = source.read_bytes()
        except FileNotFoundError:
            change.companions[companion] = b""
        except OSError as error:
            raise StrategyError(f"could not read {source.name}: {error}") from None
    _archive(state, place, old, f"taken into {created['title']}", why or old.reason, "-", change)
    return Outcome({"item": created, "taken": old.id}, f'backlog: pick up "{old.title}"', change=change)


def plan_change(state: Path, group: Group, action: str, kind: str | None, raw: dict[str, object], target: Target, why: str | None, intent: str | None) -> Outcome:
    if action == "add":
        assert kind is not None
        return _add(state, group, kind, raw, target, (intent or "").strip(), why)
    if action == "reorder":
        assert kind is not None
        return _reorder(state, group, kind, target)
    place = source_place(state, kind, raw, target, action) if group == "goals" else place_of(state, "backlog", text_value(raw.get("id")))
    old = stored(place, missing=RevisionChangedError(place, f"item {place.id} not found"))
    if raw["revision"] != old.revision:
        raise RevisionChangedError(place)
    if (place.kind in ("task", "milestone") and old.goal_id != place.goal) or (place.kind == "task" and old.milestone_id != place.milestone):
        raise StrategyError("the stored item's parent IDs do not match its location; read it again and check its state")
    if action == "set":
        return _set(place, group, raw, old)
    if action == "move":
        return _move(place, group, raw, why, target, old)
    problems = _echo_problems(raw, _dict(old), set(raw), action)
    if action == "close":
        assert why is not None
        return _close(place, group, why, target.history_file, old, problems)
    if problems:
        raise StrategyError("\n".join(problems))
    return _pick_up(place, why, target, old)
