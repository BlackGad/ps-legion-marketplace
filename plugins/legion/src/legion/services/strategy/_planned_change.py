# Plans one write: checks the request against the stored items and lists the files to write, create, move and remove.
# Nothing on disk changes here.
#
# Finished work without a parent leaves one history file (_history.py).

import json
import os
from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional, cast

from pydantic import BaseModel, TypeAdapter, ValidationError

from legion.core._strategy_models import (
    NO_GOAL,
    NO_GOAL_TITLE,
    NO_MILESTONE,
    NO_MILESTONE_TITLE,
    Result,
    TaskNumber,
)
from legion.services.artifacts._packs import project_packs
from legion.services.strategy import _history
from legion.services.strategy._places import (
    MODELS,
    STALE,
    Places,
    check_id,
    invalid_text,
    new_id,
    text_value,
)
from legion.services.strategy._read import FinishRefusalError, StrategyError, task_key
from legion.services.strategy._write_inputs import (
    FIXED,
    MOVES,
    Group,
    Target,
    WriteInput,
)
from legion.services.strategy._write_models import (
    Change,
    Content,
    Move,
    Outcome,
    Place,
    PlacedItem,
)


class RevisionChangedError(StrategyError):
    def __init__(self, place: Place, message: str = STALE) -> None:
        super().__init__(message)
        self.file = place.file.relative_to(place.state).as_posix()


def _created_item(created: PlacedItem[Any]) -> dict[str, object]:
    place = created.place
    answer: dict[str, object] = {"item": _dict(created.item)}
    if place.on_its_own:
        answer["note"] = "Added as a small request, without a milestone." if place.kind == "task" else "Added without a goal."
    return answer


def _dict(model: BaseModel) -> dict[str, object]:
    return model.model_dump(mode="json", by_alias=True, exclude_none=True, exclude={"milestones", "milestone_order", "tasks", "task_order", "queue", "task_counts"})


def _bytes(data: dict[str, object]) -> bytes:
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _order_bytes(order: list[str]) -> bytes:
    return (json.dumps(order, indent=2) + "\n").encode("utf-8")


def _utc_text(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _finished(item: Any, outcome: str, result: str, finished: str | None) -> Any:
    updated = {"status": outcome, "result": result, "finished_at": finished, "revision": item.revision + 1, "pause_note": None, "paused_at": None}
    if hasattr(item, "stage"):
        updated["stage"] = None
    return item.model_copy(update=updated)


def _parse(kind: str, raw: dict[str, object]) -> Any:
    try:
        return MODELS[kind].model_validate(raw)
    except ValidationError as error:
        raise StrategyError(invalid_text(error)) from None


def _echo_problems(raw: dict[str, object], before: dict[str, object], fields: set[str], action: str) -> list[str]:
    return [f"item.{name} cannot be changed by {action}; send its read value or omit it" for name in sorted(fields) if raw[name] != before.get(name)]


def _move_status_problem(kind: str, old_status: str, desired: object) -> str | None:
    allowed = MOVES[kind].get(old_status, [])
    if desired in allowed:
        return None
    hint = f"send item.status as {', '.join(allowed)}" if allowed else "the outcome of finished work cannot change"
    return f"cannot move {kind} from {old_status} to {desired}; {hint}"


class ChangePlanner:
    def __init__(self, places: Places, tags_for: Callable[[Iterable[str]], dict[str, str]], tags: dict[str, str]) -> None:
        self._places = places
        self._tags_for = tags_for
        self._tags = tags

    def plan(self, group: Group, action: str, item: WriteInput, why: str | None, intent: str | None) -> Outcome:
        kind, raw, target = item.kind, item.fields, item.target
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
        if not item.force and raw["revision"] != old.revision:
            raise RevisionChangedError(place)
        if (place.kind in ("task", "milestone") and old.goal_id != place.goal) or (place.kind == "task" and old.milestone_id != place.milestone):
            raise StrategyError("the stored item's parent IDs do not match its location; read it again and check its state")
        if action == "set":
            return self._set(place, group, raw, old)
        if action == "move":
            return self._move(place, group, item, why, old)
        problems = _echo_problems(raw, _dict(old), set(raw), action)
        if problems:
            raise StrategyError("\n".join(problems))
        return self._pick_up(place, why, target, old, (intent or "").strip())

    # Only newly added IDs are checked, so one that has since gone never blocks an edit.
    def _check_artifacts(self, added: Iterable[str]) -> None:
        known = project_packs(self._places.state.parents[1]).ids() if added else set()
        if missing := next((identifier for identifier in added if identifier not in known), None):
            raise StrategyError(f"This project has no artifact {missing}. List its artifacts first.")

    # A missing fixed parent goes out with its first child.
    def _need_fixed_goal(self) -> None:
        place = self._places.place("goal", NO_GOAL)
        if self._places.fixed_parent(place) is None:
            self._change.writes[place.file] = _bytes({"id": NO_GOAL, "title": NO_GOAL_TITLE, "status": "planned", "revision": 1})
            self._change.created.add(place.file)

    def _next_number(self) -> str:
        place = self._places.place("milestone", NO_MILESTONE, NO_GOAL)
        record = {"id": NO_MILESTONE, "goalId": NO_GOAL, "title": NO_MILESTONE_TITLE, "status": "planned"}
        number = revision = 1
        if found := self._places.fixed_parent(place):
            record, number, revision = _dict(found), found.last_number + 1, found.revision + 1
        else:
            self._change.created.add(place.file)
        self._change.writes[place.file] = _bytes({**record, "lastNumber": number, "revision": revision})
        return str(number)

    # Builds a planned (or open) item, and for a task its place in the plan order.
    def _create(self, kind: str, fields: dict[str, object], target: Target, from_backlog: Optional[str] = None) -> PlacedItem[Any]:
        if target.goal_id == NO_GOAL:
            self._need_fixed_goal()
        self._places.check_parents(kind, target.goal_id, target.milestone_id, require_open=True)
        probe = self._places.siblings(kind, target.goal_id, target.milestone_id)
        if kind == "task":
            number = self._next_number() if target.milestone_id == NO_MILESTONE else check_id(TaskNumber, target.number, "number")
            place = self._places.place(kind, number, target.goal_id, target.milestone_id)
            if place.file.exists():
                raise StrategyError(f"task {number} already exists")
            if os.path.lexists(place.companion):
                name = place.companion.relative_to(place.state).as_posix()
                raise StrategyError(f"{name} already exists and belongs to no task; keep its words elsewhere, commit its removal, then retry")
        else:
            place = Place(self._places.state, kind, probe.goal, id=new_id(probe.collection, ".md" if kind == "backlog" else ""))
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
        return PlacedItem(place, model)

    def _add(self, group: str, kind: str, raw: dict[str, object], target: Target, intent: str, why: Optional[str]) -> Outcome:
        created = self._create(kind, raw, target)
        self._check_artifacts(created.item.artifact_ids)
        if intent:
            quoted = _history.quote(intent)
            reason = created.item.reason if kind == "backlog" else why
            text = f"{quoted}\n\n{reason.strip()}\n" if reason and reason.strip() else f"{quoted}\n"
            self._change.companions[created.place.companion] = text.encode("utf-8")
        return Outcome(_created_item(created), f'{group}: add "{created.item.title}"', change=self._change)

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
        added = cast(list[str], after.get("artifactIds", []))
        self._check_artifacts([identifier for identifier in added if identifier not in old.artifact_ids])
        if {**before, "revision": 0} == {**after, "revision": 0}:
            return Outcome({"skip": "already done", "item": before})
        after["revision"] = old.revision + 1
        self._change.writes[place.file] = _bytes(after)
        return Outcome({"item": after}, f'{group}: set "{after["title"]}"', change=self._change)

    def _move(self, place: Place, group: str, item: WriteInput, why: Optional[str], old: Any) -> Outcome:
        raw, target = item.fields, item.target
        kind = place.kind
        desired = raw.get("status", old.status)
        goal_id = target.goal_id if kind == "milestone" and target.goal_id != place.goal else None
        if goal_id is not None and old.status in ("done", "dropped"):
            raise StrategyError("To keep its history complete, leave a finished milestone in its goal and move milestones only while they are open.")
        filing_done_goal = kind == "goal" and desired == old.status == "done"
        if item.force and desired == old.status and not filing_done_goal:
            return Outcome({"skip": "already done", "item": _dict(old)})
        update_waiting = desired == "waiting" and "waitingOn" in raw
        finishing = desired in ("done", "dropped") and (desired != old.status or filing_done_goal)
        pausing = desired == "paused" and desired != old.status
        changing = {"status"}
        if update_waiting:
            changing.add("waitingOn")
        if pausing:
            changing.add("pauseNote")
        saved_result = getattr(old, "result", None)
        if finishing and desired == "done" and not saved_result:
            changing.add("result")
        keeping_status = desired == old.status and ((kind == "milestone" and target.goal_id is not None) or update_waiting or filing_done_goal)
        problems = _echo_problems(raw, _dict(old), raw.keys() - changing - {"revision"}, "move")
        if not keeping_status and (problem := _move_status_problem(kind, old.status, desired)):
            problems.append(problem)
        if desired == "waiting" and (desired != old.status or update_waiting) and not (text_value(raw.get("waitingOn")) or "").strip():
            problems.append("waitingOn is required while waiting; send the reason in item.waitingOn")
        if pausing and raw.get("pauseNote") is None:
            problems.append("item.pauseNote: say in one line where it stopped and what comes next")
        result = (saved_result or text_value(raw.get("result"))) if desired == "done" else why
        if finishing and desired == "done" and not (result or "").strip():
            problems.append("a result is required; say in one or two sentences what came out and how it was checked")
        if problems:
            raise StrategyError("\n".join(problems))
        if finishing:
            assert desired in ("done", "dropped")
            assert result is not None
            if goal_id is not None:
                raise StrategyError("a milestone cannot move to another goal and finish in the same write")
            return self._finish(place, group, old, desired, result, item, why)
        if goal_id is None and desired == old.status and (not update_waiting or raw["waitingOn"] == old.waiting_on):
            return Outcome({"skip": "already done", "item": _dict(old)})
        return self._move_open(place, group, old, desired, raw, goal_id)

    def _move_open(self, place: Place, group: str, old: Any, desired: object, raw: dict[str, object], goal_id: str | None) -> Outcome:
        data = {**_dict(old), "status": desired, "revision": old.revision + 1}
        if desired == "waiting":
            data.update(waitingOn=raw.get("waitingOn", data.get("waitingOn")))
        elif desired != old.status:
            data.pop("waitingOn", None)
        if desired == "paused" and desired != old.status:
            data.update(pauseNote=raw["pauseNote"], pausedAt=_utc_text(datetime.now(UTC)))
        elif old.status == "paused" and desired != "paused":
            data.update(pauseNote=None, pausedAt=None)
        updated = _dict(_parse(place.kind, data))
        if goal_id is not None:
            place = self._move_milestone(place, goal_id)
            updated["goalId"] = goal_id
        self._change.writes[place.file] = _bytes(updated)
        return Outcome({"item": updated}, f'{group}: move "{old.title}"', change=self._change)

    def _finish(self, place: Place, group: str, old: Any, outcome: str, result: str, item: WriteInput, why: str | None) -> Outcome:
        if outcome == "dropped" or item.force:
            try:
                TypeAdapter(Result).validate_python(why)
            except ValidationError as error:
                raise StrategyError(f"why: {invalid_text(error)}") from None
        contents, paths, unexpected = self._places.contents(place, old)
        opened = {index: entry for index, entry in enumerate(contents[1:], 1) if entry.item.status not in ("done", "dropped")}
        keys = self._confirm_finish(place, old, item.force, opened.values(), paths) if opened else []
        if item.fields["revision"] != old.revision:
            raise RevisionChangedError(place)
        if item.force and not opened:
            hint = " and why" if outcome == "done" else " and keep why"
            raise StrategyError(f"nothing inside is open; retry without force{hint}")
        now = datetime.now(UTC)
        stamp = _utc_text(now)
        finished = old.finished_at if place.kind == "goal" and old.status == "done" else stamp
        verb = "finish" if outcome == "done" else "drop"
        subject = f'{group}: {verb} "{old.title}"'
        answer: dict[str, object] = {"id": old.id, "outcome": outcome} if keys or place.leaves else {}
        if keys:
            assert why is not None
            answer["dropped"] = keys
            for index, entry in opened.items():
                dropped = _finished(entry.item, "dropped", why, stamp)
                contents[index] = replace(entry, item=dropped)
                if not place.leaves:
                    self._change.writes[entry.place.file] = _bytes(_dict(dropped))
        if place.leaves:
            path = self._file_history(place, contents, unexpected, outcome, result, now, finished)
            if keys:
                answer["history"] = path.relative_to(place.state).as_posix()
            return Outcome(answer, subject, change=self._change, finished=place)
        updated = _dict(_finished(old, outcome, result, finished))
        self._change.writes[place.file] = _bytes(updated)
        return Outcome({**answer, "item": updated}, subject, why=result if outcome == "dropped" else "", change=self._change, finished=place)

    def _confirm_finish(self, place: Place, old: Any, force: bool, opened: Iterable[Content], paths: set[Path]) -> list[str]:
        listed = []
        for entry in opened:
            child = entry.place
            key = f"{child.milestone}/{child.id}" if child.kind == "task" else child.id
            listed.append({"key": key, "kind": child.kind, "title": entry.item.title, "status": entry.item.status})
        folder = place.folder.relative_to(place.state).as_posix() + "/"
        tags = self._tags_for(sorted(path.relative_to(place.state).as_posix() for path in paths))
        if force and tags == {name: tag for name, tag in self._tags.items() if name.startswith(folder) and tag != "none"}:
            return [entry["key"] for entry in listed]
        if place.leaves and place.id in self._places.order(place):
            tags.update(self._tags_for([place.order.relative_to(place.state).as_posix()]))
        count = len(listed)
        noun = "work item" if count == 1 else "work items"
        choices = "Ask whether to drop the open work, keep it for later, or leave this item open."
        repeat = "After the yes to dropping, repeat with force true and why, using the revision and tags"
        details = {"refused": f'"{old.title}" still has {count} open {noun} inside. Nothing was changed.', "open": listed, "revision": old.revision}
        ask = f"Settle running members. Show the owner the whole list. {choices} {repeat} in this refusal."
        rendered = json.dumps({**details, "ask": ask, "tags": tags}, indent=2, ensure_ascii=False)
        if len(rendered) <= 40_000:
            raise FinishRefusalError(rendered)
        read = f"Read goals show {place.id} first."
        if place.kind == "goal":
            read += " Read hidden tasks by exact milestone ID and check that those folder tags match the goal read."
        ask = f"Settle running members. {read} Show the owner every open item from that read. {choices} {repeat} of that same read."
        raise FinishRefusalError(json.dumps({**details, "ask": ask}, indent=2, ensure_ascii=False))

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
            if kind == "milestone" and parent.id == NO_GOAL:
                title = "Without a goal"
        if not place.order.is_file():
            self._change.created.add(place.order)
        self._change.writes[place.order] = _order_bytes(order)
        return Outcome({"order": order}, f'{group}: reorder "{title}"', change=self._change)

    def _pick_up(self, place: Place, why: Optional[str], target: Target, old: Any, intent: str) -> Outcome:
        assert target.kind is not None
        fields: dict[str, object] = {"title": target.title or old.title, "description": target.description, "artifactIds": old.artifact_ids}
        if target.kind != "task" and old.external is not None:
            fields["external"] = _dict(old)["external"]
        created = self._create(target.kind, fields, target, from_backlog=old.id)
        parked = self._places.companion(place) or b""
        # The backlog item leaves without a history file, so the new companion keeps all it said.
        kept = [f"Picked up from the backlog: {old.title}", f"Origin: {old.origin}", f"Parked because: {old.reason}"]
        if old.external is not None:
            kept.append(f"Tracker: {json.dumps(_dict(old)['external'], ensure_ascii=False)}")
        if why and why.strip():
            kept.append(f"Why: {why.strip()}")
        parts = [parked.rstrip(b"\r\n"), _history.quote(intent).encode("utf-8") if intent else b"", "\n\n".join(kept).encode("utf-8")]
        self._change.companions[created.place.companion] = b"\n\n".join(part for part in parts if part) + b"\n"
        self._remove(place)
        return Outcome({**_created_item(created), "taken": old.id}, f'backlog: pick up "{old.title}"', change=self._change)

    def _move_milestone(self, place: Place, goal_id: str) -> Place:
        if goal_id == NO_GOAL:
            self._need_fixed_goal()
        self._places.check_parents("milestone", goal_id, None, require_open=True)
        destination = self._places.place("milestone", place.id, goal_id)
        self._places.refuse_links(destination.folder)
        if destination.folder.exists():
            raise StrategyError(f"milestone {place.id} already exists in goal {goal_id}")
        for task in self._places.tasks(place):
            updated = {**_dict(task.item), "goalId": goal_id, "revision": task.item.revision + 1}
            self._change.writes[destination.folder / task.place.file.relative_to(place.folder)] = _bytes(updated)
        self._leave_order(place)
        self._change.move = Move(place.folder, destination.folder)
        return destination

    def _leave_order(self, place: Place) -> None:
        order = self._places.order(place)
        if place.id in order:
            self._change.writes[place.order] = _order_bytes([entry for entry in order if entry != place.id])

    def _file_history(self, place: Place, contents: list[Content], unexpected: list[Path], outcome: str, result: str, now: datetime, finished: str | None) -> Path:
        if unexpected:
            name, companion = (path.relative_to(place.state).as_posix() for path in (unexpected[0], place.companion))
            raise StrategyError(f"unexpected file {name}; move it out of the folder, or put its text into {companion}, commit, then retry")
        path = _history.new_path(place.state, place.kind, contents[0].item.title, now)
        # The history file is the first write, and writes come before removals.
        self._change.writes[path] = _history.text(contents, outcome, result, _utc_text(now), finished=finished)
        self._change.created.add(path)
        self._remove(place)
        return path

    def _remove(self, place: Place) -> None:
        # A companion that is absent stays listed, so the Git check notices one that was only deleted.
        for path in place.owned:
            self._places.refuse_links(path)
        self._change.removes.extend(place.owned)
        self._leave_order(place)
