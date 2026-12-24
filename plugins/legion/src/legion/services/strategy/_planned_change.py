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
    Places,
    check_id,
    invalid_text,
    text_value,
)
from legion.services.strategy._publishing import GIT_SECONDS
from legion.services.strategy._read import StrategyError, task_key
from legion.services.strategy._write_inputs import (
    CLOSABLE,
    DERIVED,
    FIXED,
    MOVES,
    Group,
    Target,
)
from legion.services.strategy._write_models import Change, Outcome, Place


class RevisionChangedError(StrategyError):
    def __init__(self, place: Place, message: str = STALE) -> None:
        super().__init__(message)
        self.file = place.file.relative_to(place.state).as_posix()


def _dict(model: BaseModel) -> dict[str, object]:
    return model.model_dump(mode="json", by_alias=True, exclude_none=True, exclude={"milestones", "milestone_order", "tasks", "task_order", "queue"})


def _bytes(data: dict[str, object]) -> bytes:
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _order_bytes(order: list[str]) -> bytes:
    return (json.dumps(order, indent=2) + "\n").encode("utf-8")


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


def _echo_problems(raw: dict[str, object], before: dict[str, object], fields: set[str], action: str) -> list[str]:
    return [f"item.{name} cannot be changed by {action}; send its read value or omit it" for name in sorted(fields) if raw[name] != before.get(name)]


def _move_status_problem(kind: str, old_status: str, desired: object) -> str | None:
    allowed = MOVES[kind].get(old_status, [])
    if desired in allowed:
        return None
    hint = f"send item.status as {', '.join(allowed)}" if allowed else "close this item if it is ready to archive"
    return f"cannot move {kind} from {old_status} to {desired}; {hint}"


def _check_children(place: Place, old: Any) -> None:
    folder = place.folder / "milestones"
    if place.kind == "goal" and folder.is_dir() and any(child.is_dir() for child in folder.iterdir()):
        raise StrategyError(f"goal {old.title} has unclosed milestones; close or drop them first")


class ChangePlanner:
    def __init__(self, places: Places) -> None:
        self._places = places
        self._change = Change()

    def plan(self, group: Group, action: str, kind: str | None, raw: dict[str, object], target: Target, why: str | None, intent: str | None) -> Outcome:
        self._change = Change()
        if action == "add":
            assert kind is not None
            return self._add(group, kind, raw, target, (intent or "").strip(), why)
        if action == "reorder":
            assert kind is not None
            return self._reorder(group, kind, target)
        places = self._places
        place = places.find(kind, raw, target, action) if group == "goals" else places.place("backlog", text_value(raw.get("id")))
        old = places.stored(place, missing=RevisionChangedError(place, f"item {place.id} not found"))
        if raw["revision"] != old.revision:
            raise RevisionChangedError(place)
        if (place.kind in ("task", "milestone") and old.goal_id != place.goal) or (place.kind == "task" and old.milestone_id != place.milestone):
            raise StrategyError("the stored item's parent IDs do not match its location; read it again and check its state")
        if action == "set":
            return self._set(place, group, raw, old)
        if action == "move":
            return self._move(place, group, raw, why, target, old)
        problems = _echo_problems(raw, _dict(old), set(raw), action)
        if action == "close":
            assert why is not None
            return self._close(place, group, why, target.history_file, old, problems)
        if problems:
            raise StrategyError("\n".join(problems))
        return self._pick_up(place, why, target, old)

    # Builds a planned (or open) item, and for a task its place in the plan order.
    def _create(self, kind: str, fields: dict[str, object], target: Target, from_backlog: Optional[str] = None) -> tuple[Place, Any]:
        self._places.check_parents(kind, target.goal_id, target.milestone_id)
        probe = self._places.siblings(kind, target.goal_id, target.milestone_id)
        if kind == "task":
            number = check_id(TaskNumber, target.number, "number")
            place = self._places.place(kind, number, target.goal_id, target.milestone_id)
            if place.file.exists():
                raise StrategyError(f"task {number} already exists")
        else:
            place = Place(self._places.state, kind, probe.goal, id=self._places.new_id(probe.collection, ".md" if kind == "backlog" else ""))
        data: dict[str, object] = {**fields, "id": place.id, "status": "open" if kind == "backlog" else "planned", "revision": 1}
        if kind in ("milestone", "task"):
            data["goalId"] = target.goal_id
        if kind == "task":
            data["milestoneId"] = target.milestone_id
        if from_backlog:
            data["fromBacklog"] = from_backlog
        model = _parse(kind, data)
        self._change.writes[place.file] = _bytes(_dict(model))
        self._change.created.add(place.file)
        if kind == "task":
            if not place.order.is_file():
                self._change.created.add(place.order)
            order = self._places.order(place)
            later = next((index for index, entry in enumerate(order) if task_key(entry) > task_key(place.id)), len(order))
            self._change.writes[place.order] = _order_bytes([*order[:later], place.id, *order[later:]])
        return place, model

    def _add(self, group: str, kind: str, raw: dict[str, object], target: Target, intent: str, why: Optional[str]) -> Outcome:
        place, model = self._create(kind, raw, target)
        if (companion := place.companion) is not None:
            quote = "\n".join(f"> {line}" if line else ">" for line in intent.splitlines())
            reason = model.reason if kind == "backlog" else why
            text = f"{quote}\n\n{reason.strip()}\n" if reason and reason.strip() else f"{quote}\n"
            self._change.companions[companion] = text.encode("utf-8")
        return Outcome({"item": _dict(model)}, f'{group}: add "{model.title}"', change=self._change)

    def _set(self, place: Place, group: str, raw: dict[str, object], old: Any) -> Outcome:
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
        self._change.writes[place.file] = _bytes(after)
        return Outcome({"item": after}, f'{group}: set "{after["title"]}"', change=self._change)

    def _move(self, place: Place, group: str, raw: dict[str, object], why: Optional[str], target: Target, old: Any) -> Outcome:
        kind = place.kind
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
            self._check_finished_children(place)
        if goal_id in (None, place.goal) and desired == old.status and (not update_waiting or raw["waitingOn"] == old.waiting_on):
            return Outcome({"skip": "already done", "item": _dict(old)})
        if desired == "dropped" and kind in ("goal", "milestone"):
            if goal_id is not None:
                raise StrategyError("a milestone cannot move to another goal and drop in the same write")
            _check_children(place, old)
            self._archive(place, old, "dropped", why or "", "-")
            return Outcome({"id": old.id, "outcome": "dropped"}, f'{group}: drop "{old.title}"', change=self._change)
        data = {**_dict(old), "status": desired, "revision": old.revision + 1}
        if desired == "waiting":
            if desired != old.status or update_waiting:
                data["waitingOn"] = raw.get("waitingOn")
        else:
            data.pop("waitingOn", None)
        if kind == "milestone" and desired == "done":
            data.pop("stage", None)
        updated = _dict(_parse(kind, data))
        if goal_id is not None and goal_id != place.goal:
            place = self._move_milestone(place, goal_id)
            updated["goalId"] = goal_id
        self._change.writes[place.file] = _bytes(updated)
        verb = "drop" if desired == "dropped" else "move"
        return Outcome({"item": updated}, f'{group}: {verb} "{old.title}"', why=why or "" if desired == "dropped" else "", change=self._change)

    def _close(self, place: Place, group: str, why: str, history_file: Optional[str], old: Any, problems: list[str]) -> Outcome:
        kind = place.kind
        if kind != "backlog" and old.status not in CLOSABLE:
            problems.append(f"cannot move {kind} from {old.status} to closed; finish or drop it first")
        link = "-"
        if kind in ("goal", "milestone"):
            try:
                link = self._places.history_link(history_file)
            except StrategyError as error:
                problems.append(str(error))
        if problems:
            raise StrategyError("\n".join(problems))
        _check_children(place, old)
        outcome = "removed" if kind == "backlog" else old.status
        self._archive(place, old, outcome, why, link)
        return Outcome({"id": old.id, "outcome": outcome}, f'{group}: close "{old.title}"', change=self._change)

    def _reorder(self, group: str, kind: str, target: Target) -> Outcome:
        self._places.check_parents(kind, target.goal_id, target.milestone_id)
        place = self._places.siblings(kind, target.goal_id, target.milestone_id)
        order = target.order or []
        names = {"goal": "goals", "milestone": "milestones", "task": "tasks", "backlog": "backlog"}
        resident = self._places.open_ids(place)
        if len(set(order)) < len(order) or not set(order) <= set(resident) or (kind == "task" and set(order) != set(resident)):
            raise StrategyError(f"invalid order for {names[kind]}")
        if order == self._places.order(place):
            return Outcome({"skip": "already done", "order": order})
        if kind == "goal":
            title = "Goals"
        elif kind == "backlog":
            title = "Backlog"
        else:
            parent = self._places.place("goal" if kind == "milestone" else "milestone", target.goal_id if kind == "milestone" else target.milestone_id, target.goal_id)
            title = self._places.stored(parent).title
        if not place.order.is_file():
            self._change.created.add(place.order)
        self._change.writes[place.order] = _order_bytes(order)
        return Outcome({"order": order}, f'{group}: reorder "{title}"', change=self._change)

    def _pick_up(self, place: Place, why: Optional[str], target: Target, old: Any) -> Outcome:
        assert target.kind is not None
        fields: dict[str, object] = {"title": target.title or old.title}
        if target.kind != "task" and old.external is not None:
            fields["external"] = _dict(old)["external"]
        destination, model = self._create(target.kind, fields, target, from_backlog=old.id)
        if (companion := destination.companion) is not None:
            source = place.companion
            assert source is not None
            self._places.refuse_links(source)
            try:
                self._change.companions[companion] = source.read_bytes()
            except FileNotFoundError:
                self._change.companions[companion] = b""
            except OSError as error:
                raise StrategyError(f"could not read {source.name}: {error}") from None
        self._archive(place, old, f"taken into {model.title}", why or old.reason, "-")
        return Outcome({"item": _dict(model), "taken": old.id}, f'backlog: pick up "{old.title}"', change=self._change)

    def _move_milestone(self, place: Place, goal_id: str) -> Place:
        self._places.check_parents("milestone", goal_id, None)
        destination = self._places.place("milestone", place.id, goal_id)
        self._places.refuse_links(destination.folder)
        if destination.folder.exists():
            raise StrategyError(f"milestone {place.id} already exists in goal {goal_id}")
        for task_place, task in self._places.tasks(place):
            updated = {**_dict(task), "goalId": goal_id, "revision": task.revision + 1}
            self._change.writes[destination.folder / task_place.file.relative_to(place.folder)] = _bytes(updated)
        self._leave_order(place)
        self._change.move = (place.folder, destination.folder)
        return destination

    def _leave_order(self, place: Place) -> None:
        order = self._places.order(place)
        if place.id in order:
            self._change.writes[place.order] = _order_bytes([entry for entry in order if entry != place.id])

    def _remove(self, place: Place) -> None:
        # A companion the agent never wrote does not exist, and Git would reject it as a pathspec.
        owned = [path for path in place.owned if path.exists()]
        for path in owned:
            self._places.refuse_links(path)
        self._change.removes.extend(owned)
        self._leave_order(place)

    def _archive(self, place: Place, old: Any, outcome: str, why: str, link: str) -> None:
        now = datetime.now(UTC)
        date = now.date().isoformat()
        if place.kind == "backlog":
            self._add_history("backlog", [old.id, old.title, date, outcome, why], now)
        else:
            parent = "-"
            if place.kind == "task":
                parent = self._places.stored(self._places.place("milestone", place.milestone, place.goal), missing=f"item {place.milestone} not found").title
            elif place.kind == "milestone":
                parent = self._places.stored(self._places.place("goal", place.goal), missing=f"item {place.goal} not found").title
                for task_place, task in self._places.tasks(place):
                    if task.status == "dropped":
                        reason = self._task_drop_reason(task_place) or why
                        self._add_history("goals", [task.id, "task", task.title, old.title, date, "dropped", reason, "-"], now)
            self._add_history("goals", [old.id, place.kind, old.title, parent, date, outcome, why, link], now)
        self._remove(place)

    def _add_history(self, prefix: str, cells: list[str], now: datetime) -> None:
        path = self._places.state / "history" / f"{prefix}-{now.year}.md"
        header = (
            "| id | title | date | outcome | why |\n| --- | --- | --- | --- | --- |\n"
            if prefix == "backlog"
            else "| id | kind | title | parent | date | outcome | why | link |\n| --- | --- | --- | --- | --- | --- | --- | --- |\n"
        )
        if not path.is_file():
            self._change.created.add(path)
        existing = self._change.writes.get(path) or (path.read_bytes() if path.is_file() else header.encode("utf-8"))
        self._change.writes[path] = existing + _row(cells).encode("utf-8")

    def _task_drop_reason(self, place: Place) -> str:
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

    def _check_finished_children(self, place: Place) -> None:
        # Planned work goes straight to done only when nothing under it, at any depth, is unfinished.
        if place.kind == "milestone":
            self._finished_tasks(place)
        elif place.kind == "goal":
            milestones = Place(place.state, "milestone", place.id)
            self._places.refuse_links(milestones.collection)
            if milestones.collection.exists() and not milestones.collection.is_dir():
                raise StrategyError(f"goal {place.id}: milestones is not a folder")
            if milestones.collection.is_dir():
                for child in sorted(milestones.collection.iterdir()):
                    if child.is_dir():
                        self._finished_milestone(place.id, child.name)

    def _finished_milestone(self, goal: str, name: str) -> None:
        place = self._places.place("milestone", name, goal)
        milestone = self._places.stored(place, missing=f"milestone {name} has no milestone.json")
        if milestone.id != name or milestone.goal_id != goal:
            raise StrategyError(f"milestone {name} does not belong in goal {goal}")
        if milestone.status not in ("done", "dropped"):
            raise StrategyError(f"milestone {milestone.title} is unfinished; finish or drop it first")
        self._finished_tasks(place)

    def _finished_tasks(self, milestone: Place) -> None:
        tasks = Place(milestone.state, "task", milestone.goal, milestone.id)
        self._places.refuse_links(tasks.collection)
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
            place = self._places.place("task", path.stem, milestone.goal, milestone.id)
            task = self._places.stored(place)
            if task.id != path.stem or task.goal_id != milestone.goal or task.milestone_id != milestone.id:
                raise StrategyError(f"task {path.stem} does not belong in milestone {milestone.id}")
            if task.status not in ("done", "dropped"):
                raise StrategyError(f"task {task.title} is unfinished; finish or drop it first")
