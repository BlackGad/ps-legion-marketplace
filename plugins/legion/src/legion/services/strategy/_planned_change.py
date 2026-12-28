# Plans one write: checks the request against the stored items and lists the files to write, create, move and remove.
# Nothing on disk changes here.
#
# A removed item leaves its files and one history file (_history.py).

import json
from datetime import UTC, datetime
from typing import Any, Optional

from pydantic import BaseModel, ValidationError

from legion.core._strategy_models import TaskNumber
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
from legion.services.strategy._read import StrategyError, task_key
from legion.services.strategy._write_inputs import (
    CLOSABLE,
    FIXED,
    MOVES,
    Group,
    Target,
    WriteInput,
)
from legion.services.strategy._write_models import (
    Change,
    Move,
    Outcome,
    Place,
    PlacedItem,
)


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


def _utc_text(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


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
    hint = f"send item.status as {', '.join(allowed)}" if allowed else "close this item if it is ready to archive"
    return f"cannot move {kind} from {old_status} to {desired}; {hint}"


def _check_children(place: Place, old: Any) -> None:
    folder = place.folder / "milestones"
    if place.kind == "goal" and folder.is_dir() and any(child.is_dir() for child in folder.iterdir()):
        raise StrategyError(f"goal {old.title} has unclosed milestones; close or drop them first")


class ChangePlanner:
    def __init__(self, places: Places) -> None:
        self._places = places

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
    def _create(self, kind: str, fields: dict[str, object], target: Target, from_backlog: Optional[str] = None) -> PlacedItem[Any]:
        self._places.check_parents(kind, target.goal_id, target.milestone_id)
        probe = self._places.siblings(kind, target.goal_id, target.milestone_id)
        if kind == "task":
            number = check_id(TaskNumber, target.number, "number")
            place = self._places.place(kind, number, target.goal_id, target.milestone_id)
            if place.file.exists():
                raise StrategyError(f"task {number} already exists")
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
        if intent:
            quoted = _history.quote(intent)
            reason = created.item.reason if kind == "backlog" else why
            text = f"{quoted}\n\n{reason.strip()}\n" if reason and reason.strip() else f"{quoted}\n"
            self._change.companions[created.place.companion] = text.encode("utf-8")
        return Outcome({"item": _dict(created.item)}, f'{group}: add "{created.item.title}"', change=self._change)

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
        finishing = kind != "backlog" and desired in ("done", "dropped") and desired != old.status
        changing = {"status", "waitingOn"} if update_waiting else {"status"}
        if finishing and desired == "done":
            changing.add("result")
        goal_id = target.goal_id if kind == "milestone" and target.goal_id != place.goal else None
        keeping_status = desired == old.status and ((kind == "milestone" and target.goal_id is not None) or update_waiting)
        problems = _echo_problems(raw, _dict(old), raw.keys() - changing, "move")
        if not keeping_status and (problem := _move_status_problem(kind, old.status, desired)):
            problems.append(problem)
        if desired == "waiting" and (desired != old.status or update_waiting) and not (text_value(raw.get("waitingOn")) or "").strip():
            problems.append("waitingOn is required while waiting; send the reason in item.waitingOn")
        if finishing and desired == "done" and not (text_value(raw.get("result")) or "").strip():
            problems.append("a result is required; say in one or two sentences what came out and how it was checked")
        if problems:
            raise StrategyError("\n".join(problems))
        if kind != "backlog" and old.status == "planned" and desired == "done":
            self._check_finished_children(place, old, goal_id)
        if goal_id is None and desired == old.status and (not update_waiting or raw["waitingOn"] == old.waiting_on):
            return Outcome({"skip": "already done", "item": _dict(old)})
        if desired == "dropped" and kind in ("goal", "milestone"):
            if goal_id is not None:
                raise StrategyError("a milestone cannot move to another goal and drop in the same write")
            _check_children(place, old)
            self._file_history(place, old, "dropped", why or "", dropped_now=True)
            return Outcome({"id": old.id, "outcome": "dropped"}, f'{group}: drop "{old.title}"', change=self._change)
        data = {**_dict(old), "status": desired, "revision": old.revision + 1}
        if desired == "waiting":
            if desired != old.status or update_waiting:
                data["waitingOn"] = raw.get("waitingOn")
        else:
            data.pop("waitingOn", None)
        if finishing:
            data |= {"result": raw.get("result") if desired == "done" else why, "finishedAt": _utc_text(datetime.now(UTC))}
        if kind == "milestone" and desired == "done":
            data.pop("stage", None)
        updated = _dict(_parse(kind, data))
        if goal_id is not None:
            place = self._move_milestone(place, goal_id)
            updated["goalId"] = goal_id
        self._change.writes[place.file] = _bytes(updated)
        verb = "drop" if desired == "dropped" else "move"
        return Outcome({"item": updated}, f'{group}: {verb} "{old.title}"', why=why or "" if desired == "dropped" else "", change=self._change)

    def _close(self, place: Place, group: str, why: str, history_file: Optional[str], old: Any, problems: list[str]) -> Outcome:
        kind = place.kind
        if kind != "backlog" and old.status not in CLOSABLE:
            problems.append(f"cannot move {kind} from {old.status} to closed; finish or drop it first")
        link = None
        if kind in ("goal", "milestone"):
            try:
                link = self._places.history_link(history_file)
            except StrategyError as error:
                problems.append(str(error))
        if problems:
            raise StrategyError("\n".join(problems))
        _check_children(place, old)
        outcome = "removed" if kind == "backlog" else old.status
        self._file_history(place, old, outcome, why, link=link)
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
        fields: dict[str, object] = {"title": target.title or old.title, "description": target.description}
        if target.kind != "task" and old.external is not None:
            fields["external"] = _dict(old)["external"]
        created = self._create(target.kind, fields, target, from_backlog=old.id)
        source = place.companion
        self._places.refuse_links(source)
        try:
            parked = source.read_bytes()
        except FileNotFoundError:
            parked = b""
        except OSError as error:
            raise StrategyError(f"could not read {source.name}: {error}") from None
        # The backlog item leaves without a history file, so the new companion keeps all it said.
        kept = [f"Picked up from the backlog: {old.title}", f"Origin: {old.origin}", f"Parked because: {old.reason}"]
        if old.external is not None:
            kept.append(f"Tracker: {json.dumps(_dict(old)['external'], ensure_ascii=False)}")
        if why and why.strip():
            kept.append(f"Why: {why.strip()}")
        parts = [parked.rstrip(b"\r\n"), "\n\n".join(kept).encode("utf-8")]
        self._change.companions[created.place.companion] = b"\n\n".join(part for part in parts if part) + b"\n"
        self._remove(place)
        return Outcome({"item": _dict(created.item), "taken": old.id}, f'backlog: pick up "{old.title}"', change=self._change)

    def _move_milestone(self, place: Place, goal_id: str) -> Place:
        self._places.check_parents("milestone", goal_id, None)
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

    def _file_history(self, place: Place, old: Any, outcome: str, why: str, *, link: Optional[str] = None, dropped_now: bool = False) -> None:
        contents, unexpected = self._places.contents(place, old)
        if unexpected:
            name, companion = (path.relative_to(place.state).as_posix() for path in (unexpected[0], place.companion))
            raise StrategyError(f"unexpected file {name}; move it out of the folder, or put its text into {companion}, commit, then retry")
        parent = None
        if place.kind == "task":
            parent = self._places.stored(self._places.place("milestone", place.milestone, place.goal), missing=f"item {place.milestone} not found").title
        elif place.kind == "milestone":
            parent = self._places.stored(self._places.place("goal", place.goal), missing=f"item {place.goal} not found").title
        now = datetime.now(UTC)
        closed = _utc_text(now)
        try:
            data = _history.text(contents, outcome, why, closed, finished=closed if dropped_now else None, parent=parent, link=link)
        except ValueError as error:
            raise StrategyError(str(error)) from None
        path = _history.new_path(place.state, place.kind, old.title, now)
        # The history file is the first write, and writes come before removals.
        self._change.writes[path] = data
        self._change.created.add(path)
        self._remove(place)

    def _remove(self, place: Place) -> None:
        # A companion nobody wrote does not exist, and Git would reject it as a pathspec.
        owned = [path for path in place.owned if path.exists()]
        for path in owned:
            self._places.refuse_links(path)
        self._change.removes.extend(owned)
        self._leave_order(place)

    def _check_finished_children(self, place: Place, old: Any, goal_id: Optional[str]) -> None:
        # Planned work goes straight to done only when nothing under it, at any depth, is unfinished.
        if goal_id is not None:
            raise StrategyError("a milestone cannot move to another goal and finish in the same write")
        contents, _ = self._places.contents(place, old)
        for content in contents[1:]:
            if content.item.status not in ("done", "dropped"):
                raise StrategyError(f"{content.place.kind} {content.item.title} is unfinished; finish or drop it first")
