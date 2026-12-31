from dataclasses import dataclass
from typing import (
    Any,
    Literal,
    cast,
    get_args,
)

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
)
from pydantic.alias_generators import to_camel

from legion.core._strategy_models import (
    NO_GOAL,
    NO_MILESTONE,
    ArtifactIds,
    BacklogStatus,
    Description,
    External,
    MilestoneStage,
    PauseNote,
    Result,
    Revision,
    TaskNumber,
    TimestampId,
    Title,
    UtcTime,
    Words,
    WorkStatus,
)
from legion.services.strategy._read import StrategyError

Group = Literal["goals", "backlog"]
Kind = Literal["goal", "milestone", "task"]
ItemId = TimestampId | TaskNumber
# Hand-built, reason: JSON Schema keywords and values depend on the field type.
Schema = dict[str, Any]

DERIVED = {"milestones", "milestoneOrder", "tasks", "taskOrder", "taskCounts", "queue"}
FIXED = {"id", "status", "waitingOn", "fromBacklog", "goalId", "milestoneId", "origin", "result", "finishedAt", "pauseNote", "pausedAt"}
WORK_MOVES = {
    "planned": ["active", "done", "dropped"],
    "active": ["waiting", "paused", "done", "dropped"],
    "waiting": ["active", "done", "dropped"],
    "paused": ["active", "done", "dropped"],
}
MOVES = {
    **dict.fromkeys(("goal", "milestone", "task"), WORK_MOVES),
    "backlog": {"open": ["planned", "done", "dropped"], "planned": ["open", "done", "dropped"]},
}
BacklogMoveStatus = Literal["open", "planned", "done", "dropped"]

FIELDS = ConfigDict(strict=True, alias_generator=to_camel, populate_by_name=True)


class Item(BaseModel):
    model_config = FIELDS
    id: ItemId | None = None
    revision: Revision | None = None
    title: Title | None = None
    description: Description | None = None
    external: External | None = None
    artifact_ids: ArtifactIds = Field(default_factory=list)
    status: WorkStatus | BacklogStatus | None = None
    goal_id: TimestampId | None = None
    milestone_id: TimestampId | None = None
    from_backlog: TimestampId | None = None
    waiting_on: Words | None = None
    stage: MilestoneStage | None = None
    origin: Words | None = None
    reason: Words | None = None
    result: Result | None = None
    finished_at: Words | None = None
    pause_note: PauseNote | None = None
    paused_at: UtcTime | None = None

    @field_validator("description")
    @classmethod
    def _description_text(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("send a description or omit this field")
        return value


class Target(BaseModel):
    model_config = FIELDS
    kind: Kind | None = None
    goal_id: TimestampId | None = None
    milestone_id: TimestampId | None = None
    number: TaskNumber | None = None
    title: Title | None = None
    description: Description | None = None
    order: list[ItemId] | None = None


WORK = "title? description? external? artifactIds? fromBacklog? waitingOn? stage? goalId? milestoneId? result? finishedAt? pauseNote? pausedAt?"
PARKED = "title? external? artifactIds? origin? reason?"
SOURCE = "kind? goalId? milestoneId?"
# Each row lists item, target and other keys. A trailing ? marks optional keys.
_WRITE_FIELDS = {
    "goals": {
        "add": {
            "goal": ("title description external? artifactIds?", "kind", "intent why?"),
            "milestone": ("title description external? artifactIds?", "kind goalId?", "intent why?"),
            "task": ("title description artifactIds?", "kind goalId? milestoneId? number?", "intent?"),
        },
        "set": {"": (f"id revision status? {WORK}", SOURCE, "")},
        "move": {
            "": (f"id revision status {WORK}", "kind?", "why? force?"),
            "reparent": (f"id revision status? {WORK}", "kind? goalId", "why?"),
        },
        "reorder": {
            "goal": ("", "kind order", ""),
            "milestone": ("", "kind goalId? order", ""),
            "task": ("", "kind goalId? milestoneId? order", ""),
        },
    },
    "backlog": {
        "add": {"": ("title origin reason external? artifactIds?", "", "intent")},
        "set": {"": (f"id revision status? {PARKED}", "", "")},
        "move": {"": (f"id revision status {PARKED} result?", "", "why?")},
        "reorder": {"": ("", "order", "")},
        "pick_up": {
            "goal": (f"id revision status? {PARKED}", "kind description title?", "why?"),
            "milestone": (f"id revision status? {PARKED}", "kind goalId? description title?", "why?"),
            "task": (f"id revision status? {PARKED}", "kind goalId? milestoneId? number? description title?", "why? intent?"),
        },
    },
}


def _kind(action: str, item: dict[str, object], scope: dict[str, object], problems: list[str]) -> Kind | None:
    explicit = scope.get("kind")
    kind = cast(Kind, explicit) if explicit in get_args(Kind) else None
    if action in ("add", "reorder", "pick_up"):
        return kind
    identifier = item.get("id")
    numbered = isinstance(identifier, str) and identifier.partition(".")[0].isdigit()
    hint: Kind | None = None
    if item.get("milestoneId") is not None or numbered:
        hint = "task"
    elif item.get("goalId") is not None:
        hint = "milestone"
    if kind and ((hint and kind != hint) or (kind == "task" and isinstance(identifier, str) and not numbered)):
        problems.append(f"target.kind: item {identifier} not found as {kind}; check its kind and parent IDs")
    return hint or kind or ("milestone" if action == "move" and scope.get("goalId") is not None else None)


def _keys(data: dict[str, object], spec: str, problems: list[str], prefix: str = "") -> None:
    keys = spec.split()
    for key in keys:
        if not key.endswith("?") and data.get(key) is None:
            problems.append(f"{prefix}{key}: required; send this field")
    for key in sorted(data.keys() - {key.rstrip("?") for key in keys}):
        problems.append(f"{prefix}{key}: not accepted; omit this field")


def _model[Model: BaseModel](model: type[Model], value: object, prefix: str, problems: list[str]) -> Model:
    try:
        return model.model_validate(value)
    except ValidationError as error:
        for issue in error.errors(include_url=False, include_input=False):
            path = ".".join(map(str, (prefix, *issue["loc"])))
            problems.append(f"{path}: {issue['msg']}")
        return model.model_construct()


@dataclass(frozen=True)
class WriteInput:
    kind: str | None
    fields: dict[str, object]
    target: Target
    force: bool = False


def _move_details(group: Group, arguments: dict[str, object], status: object, problems: list[str]) -> None:
    force, why = arguments.get("force"), arguments.get("why")
    if group == "goals" and "force" in arguments:
        if type(force) is not bool:
            problems.append("force: send a boolean")
        if status not in ("done", "dropped"):
            problems.append("force: only accepted with done or dropped")
    confirmed = group == "goals" and force is True
    if (status == "dropped" or confirmed) and (not isinstance(why, str) or not why.strip()):
        problems.append("a reason is required; send nonblank why when dropping")
    if status == "done" and why is not None and not confirmed:
        problems.append("why: not used with done; put it into item.result")


def _parent_target(action: str, target: Target, scope: dict[str, object], intent: object, problems: list[str]) -> Target:
    if target.kind == "milestone":
        return target.model_copy(update={"goal_id": target.goal_id or NO_GOAL})
    if target.kind != "task":
        return target
    goal, milestone = target.goal_id, target.milestone_id
    if goal and not milestone:
        problems.append("target.milestoneId: required; name the milestone, or omit both for a small request")
        return target
    milestone = milestone or NO_MILESTONE
    if action != "reorder":
        if milestone == NO_MILESTONE:
            if "number" in scope:
                problems.append("target.number: Legion numbers small requests")
            if intent is None:
                problems.append("intent: required for a small request; send the owner's words")
        elif target.number is None:
            problems.append("target.number: required; send this field")
    return target.model_copy(update={"goal_id": goal or NO_GOAL, "milestone_id": milestone})


def validate_write(group: Group, arguments: dict[str, object]) -> WriteInput:
    actions = _WRITE_FIELDS[group]
    action = arguments.get("action")
    item, raw_target = arguments.get("item", {}), arguments.get("target", {})
    if isinstance(item, dict):
        item = {key: value for key, value in item.items() if key not in DERIVED}
    problems: list[str] = []
    fields = item if isinstance(item, dict) else {}
    scope = raw_target if isinstance(raw_target, dict) else {}
    kind = None
    if isinstance(action, str) and action in actions:
        kind = _kind(action, fields, scope, problems) if group == "goals" or action == "pick_up" else "backlog"
        variants = actions[action]
        variant = "reparent" if action == "move" and kind == "milestone" and scope.get("goalId") is not None else (kind or "")
        row = variants.get(variant) or variants.get("")
        if row is None:
            problems.append("target.kind: send goal, milestone or task")
            _model(Item, item, "item", problems)
        else:
            item_keys, target_keys, other = row
            if item_keys:
                _keys(fields, item_keys, problems, "item.")
                _model(Item, item, "item", problems)
            if target_keys:
                _keys(scope, target_keys, problems, "target.")
            root = "action tags repo?" + (" item" if item_keys else "") + (" target?" if target_keys else "")
            _keys({key: value for key, value in arguments.items() if key != "target" or value != {}}, f"{root} {other}", problems)
            status = fields.get("status")
            statuses = (BacklogMoveStatus if action == "move" else BacklogStatus) if group == "backlog" else WorkStatus
            if item_keys and isinstance(status, str) and status not in get_args(statuses):
                problems.append(f"item.status: send one of {', '.join(get_args(statuses))}")
            if action == "move":
                _move_details(group, arguments, status, problems)
    else:
        problems.append(f"action: send one of {', '.join(actions)}")
    target = _model(Target, {} if raw_target is None else raw_target, "target", problems)
    if action in ("add", "pick_up", "reorder"):
        target = _parent_target(cast(str, action), target, scope, arguments.get("intent"), problems)
    if group == "goals" and action != "add" and any(entry in (NO_GOAL, NO_MILESTONE) for entry in (fields.get("id"), *(target.order or []))):
        problems.append("this place for work without a parent cannot be changed")
    tags = arguments.get("tags")
    if tags is not None and (not isinstance(tags, dict) or any(not isinstance(key, str) or not isinstance(value, str) for key, value in tags.items())):
        problems.append("tags: send an object mapping paths to tag strings")
    for name in ("repo", "why", "intent"):
        value = arguments.get(name)
        if value is not None and not isinstance(value, str):
            problems.append(f"{name}: send a string")
        elif isinstance(value, str) and not value.strip() and name == "intent":
            problems.append(f"{name}: send nonblank text")
    if problems:
        raise StrategyError("Input validation error:\n" + "\n".join(problems))
    return WriteInput(kind, fields, target, arguments.get("force") is True)


def _compact(node: Any, definitions: Schema) -> Any:
    if isinstance(node, list):
        return [_compact(value, definitions) for value in node]
    if not isinstance(node, dict):
        return node
    if "$ref" in node:
        return _compact(definitions[node["$ref"].rsplit("/", 1)[-1]], definitions)
    if "anyOf" in node:
        choices = [value for value in node["anyOf"] if value.get("type") != "null"]
        if len(choices) == 1:
            return _compact(choices[0], definitions)
        if all("enum" in value for value in choices):
            return {"type": "string", "enum": [entry for value in choices for entry in value["enum"]]}
        return {"anyOf": _compact(choices, definitions)}
    return {key: _compact(value, definitions) for key, value in node.items() if key not in {"title", "default"} or isinstance(value, dict)}


def input_schema(group: Group) -> Schema:
    actions = _WRITE_FIELDS[group]
    guide = []
    properties: Schema = {
        "repo": {"type": "string", "description": "Checkout path (default: cwd)."},
        "tags": {
            "type": "object",
            "additionalProperties": {"type": "string"},
            "description": "Copy whole tag maps (state-relative POSIX paths) from the latest reads. Extra entries are ignored. Include order tags (none if absent). Use {} if unneeded.",
        },
        "why": {"type": "string", "description": "Nonblank for a drop (at most 1000 characters)."},
        "intent": {"type": "string", "pattern": r"\S", "description": "Owner's shaped words for the companion."},
    }
    for name, model, index in (("item", Item, 0), ("target", Target, 1)):
        schema = model.model_json_schema()
        used = {key.rstrip("?") for variants in actions.values() for row in variants.values() for key in row[index].split()}
        fields = {key: _compact(value, schema.get("$defs", {})) for key, value in schema["properties"].items() if key in used}
        properties[name] = {"type": "object", "properties": fields}
    for action, variants in actions.items():
        for variant, (item, target, other) in variants.items():
            parts = []
            if item:
                parts.append(f"item({item.replace(' ', ',')})" if action == "add" else "item")
            if target:
                optional = "?" if all(key.endswith("?") for key in target.split()) else ""
                parts.append(f"target{optional}({target.replace(' ', ',')})")
            guide.append(f"{' '.join(filter(None, (action, variant)))}: {' '.join(parts + other.split())}")
    properties["action"] = {"type": "string", "enum": list(actions), "description": "? optional.\n" + "\n".join(guide)}
    item = properties["item"]
    fields = item["properties"]
    editable = ", ".join(name for name in fields if name not in FIXED | {"revision"})
    item["description"] = f"Existing: id, revision. Set edits {editable}. Echo other read fields unchanged. Ignore read projections."
    statuses = BacklogMoveStatus if group == "backlog" else WorkStatus
    moves = MOVES["backlog" if group == "backlog" else "goal"]
    transitions = ". ".join(f"{status} to {', '.join(destinations)}" for status, destinations in moves.items())
    fields["status"] = {"type": "string", "enum": list(get_args(statuses)), "description": f"Required for move. {transitions}."}
    target = properties["target"]["properties"]
    target["order"]["description"] = "Unique open sibling IDs."
    timestamp = target["goalId"]
    definitions = {"timeId": timestamp, "taskId": target["number"]}
    time_ref = {"$ref": "#/$defs/timeId"}
    task_ref = {"$ref": "#/$defs/taskId"}
    for name in ("goalId", "milestoneId"):
        target[name] = time_ref.copy()
    target["milestoneId"]["description"] = "With no goal, names a milestone on its own. A task with neither parent is a small request."
    target["number"] = {**task_ref, "description": "Required for a task in a milestone. Omit for a small request and send intent."}
    fields["id"] = time_ref.copy()
    fields["artifactIds"]["description"] = "Project artifacts, the whole list. [] clears."
    target["order"]["items"] = time_ref
    if group == "goals":
        properties["force"] = {
            "type": "boolean",
            "description": "Done or dropped only. After the owner approves dropping the open descendants, send true with why and the tags of the list the owner approved.",
        }
        definitions["itemId"] = {"anyOf": [time_ref, task_ref]}
        fields["id"] = {"$ref": "#/$defs/itemId", "description": "Kind is inferred from id and parent IDs. If ambiguous, send item.goalId, item.milestoneId or target.kind."}
        target["order"]["items"] = {"$ref": "#/$defs/itemId"}
        target["order"]["description"] += " Include every task number."
        for name in ("goalId", "milestoneId", "fromBacklog"):
            fields[name] = time_ref
        fields["status"]["description"] += " Optional for reparent. Pausing needs pauseNote. Done and dropped with open descendants need force. Waiting needs waitingOn unless kept."
        fields["pausedAt"]["description"] = "Set by Legion."
        fields["result"]["description"] = "Move to done: what came out and how it was checked."
        fields["finishedAt"]["description"] = "Set by Legion."
        fields["stage"]["description"] = "Active, waiting or paused milestones. Null clears."
        fields["external"]["description"] = "Goals and milestones. Null clears in set."
        target["goalId"]["description"] = "Omit to add a milestone on its own. For reparent, send the destination goal or 20000101-000000-0000. Source parents go in item."
    else:
        fields["result"]["description"] = "Move to done: say where it was built, after the owner agrees."
    for name in ("external", "stage"):
        if name in fields:
            field = fields[name]
            description = field.pop("description", "Null clears in set.")
            fields[name] = {"anyOf": [field, {"type": "null"}], "description": description}
    return {"type": "object", "properties": properties, "required": ["action", "tags"], "additionalProperties": False, "$defs": definitions}
