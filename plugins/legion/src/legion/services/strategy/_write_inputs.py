from typing import (
    Annotated,
    Any,
    Literal,
    get_args,
)

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
)
from pydantic.alias_generators import to_camel

from legion.core._strategy_models import (
    BacklogStatus,
    External,
    MilestoneStage,
    Revision,
    TaskNumber,
    TimestampId,
    Title,
    Words,
    WorkStatus,
)
from legion.services.strategy._read import StrategyError

Group = Literal["goals", "backlog"]
Kind = Literal["goal", "milestone", "task"]
ItemId = TimestampId | TaskNumber
Nonblank = Annotated[str, Field(pattern=r"\S")]
Intent = Annotated[Nonblank, Field(description="The owner's shaped words for the Markdown companion.")]
# Hand-built, reason: the keywords and values of a JSON Schema depend on its field type.
Schema = dict[str, Any]

# Creation metadata is supplied by Legion. Read decorations describe children, not edits.
ASSIGNED = {"id", "status", "revision", "goalId", "milestoneId", "fromBacklog", "waitingOn"}
DERIVED = {"milestones", "milestoneOrder", "tasks", "taskOrder", "queue"}
FIXED = {"id", "status", "waitingOn", "fromBacklog", "goalId", "milestoneId", "origin"}
WORK_MOVES = {
    "planned": ["active", "done", "dropped"],
    "active": ["waiting", "paused", "done", "dropped"],
    "waiting": ["active", "dropped"],
    "paused": ["active", "dropped"],
}
MOVES = {
    "goal": WORK_MOVES,
    "milestone": WORK_MOVES,
    "task": {"planned": ["active", "done", "dropped"], "active": ["waiting", "done", "dropped"], "waiting": ["active", "dropped"]},
    "backlog": {"open": ["planned"], "planned": ["open"]},
}
CLOSABLE = ["done", "dropped"]


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, alias_generator=to_camel, populate_by_name=True)


class Target(_Input):
    kind: Kind | None = None
    goal_id: TimestampId | None = None
    milestone_id: TimestampId | None = None
    number: TaskNumber | None = None
    title: Title | None = None
    order: list[ItemId] | None = None
    history_file: Nonblank | None = None


class NewItem(_Input):
    title: Title


class NewWork(NewItem):
    external: External | None = None


class NewBacklog(NewWork):
    origin: Words
    reason: Words


class ItemRef(_Input):
    id: ItemId
    revision: Revision
    title: Title | None = None
    external: External | None = None


class _WorkRef(ItemRef):
    goal_id: TimestampId | None = None
    milestone_id: TimestampId | None = None
    from_backlog: TimestampId | None = None
    waiting_on: Words | None = None
    stage: MilestoneStage | None = None


class WorkRef(_WorkRef):
    status: WorkStatus | None = None


class WorkMove(_WorkRef):
    status: WorkStatus


class _BacklogRef(ItemRef):
    id: TimestampId
    origin: Words | None = None
    reason: Words | None = None


class BacklogRef(_BacklogRef):
    status: BacklogStatus | None = None


class BacklogMove(_BacklogRef):
    status: BacklogStatus


class SourceTarget(_Input):
    kind: Kind | None = None
    goal_id: TimestampId | None = None
    milestone_id: TimestampId | None = None


class ReparentTarget(_Input):
    goal_id: TimestampId
    kind: Literal["milestone"] | None = None
    milestone_id: TimestampId | None = None


class GoalTarget(_Input):
    kind: Literal["goal"]


class MilestoneTarget(_Input):
    kind: Literal["milestone"]
    goal_id: TimestampId


class TaskTarget(_Input):
    kind: Literal["task"]
    goal_id: TimestampId
    milestone_id: TimestampId
    number: TaskNumber


class CloseTarget(SourceTarget):
    history_file: Annotated[Nonblank, Field(description="Existing file relative to state/history.")]


class GoalOrder(GoalTarget):
    order: list[TimestampId]


class MilestoneOrder(MilestoneTarget):
    order: list[TimestampId]


class TaskOrder(_Input):
    kind: Literal["task"]
    goal_id: TimestampId
    milestone_id: TimestampId
    order: list[TaskNumber]


class BacklogOrder(_Input):
    order: list[TimestampId]


class PickGoal(GoalTarget):
    title: Title | None = None


class PickMilestone(MilestoneTarget):
    title: Title | None = None


class PickTask(TaskTarget):
    title: Title | None = None


class WriteInput(_Input):
    action: str
    repo: Annotated[str | None, Field(description="Checkout path. Defaults to the current directory.")] = None
    tags: Annotated[dict[str, str], Field(description="State-relative POSIX paths and tags from goals or backlog reads. Include affected order files (none if absent). Use {} if no file needs a tag.")]


class _AddWork(WriteInput):
    item: NewWork
    intent: Intent
    why: str | None = None


class AddGoal(_AddWork):
    target: GoalTarget


class AddMilestone(_AddWork):
    target: MilestoneTarget


class AddTask(WriteInput):
    item: NewItem
    target: TaskTarget


class SetWork(WriteInput):
    item: WorkRef
    target: SourceTarget | None = None


class MoveWork(WriteInput):
    item: WorkMove
    target: SourceTarget | None = None
    why: str | None = None


class ReparentMilestone(WriteInput):
    item: WorkRef
    target: ReparentTarget
    why: str | None = None


class CloseTask(SetWork):
    why: Nonblank


class CloseWork(WriteInput):
    item: WorkRef
    target: CloseTarget
    why: Nonblank


class ReorderGoals(WriteInput):
    target: GoalOrder


class ReorderMilestones(WriteInput):
    target: MilestoneOrder


class ReorderTasks(WriteInput):
    target: TaskOrder


class AddBacklog(WriteInput):
    item: NewBacklog
    intent: Intent


class SetBacklog(WriteInput):
    item: BacklogRef


class MoveBacklog(WriteInput):
    item: BacklogMove
    why: str | None = None


class CloseBacklog(SetBacklog):
    why: Nonblank


class ReorderBacklog(WriteInput):
    target: BacklogOrder


class _PickUp(SetBacklog):
    why: str | None = None


class PickUpGoal(_PickUp):
    target: PickGoal


class PickUpMilestone(_PickUp):
    target: PickMilestone


class PickUpTask(_PickUp):
    target: PickTask


GOALS: dict[str, dict[str, type[WriteInput]]] = {
    "add": {"goal": AddGoal, "milestone": AddMilestone, "task": AddTask},
    "set": {"": SetWork},
    "move": {"": MoveWork, "milestone with destination": ReparentMilestone},
    "reorder": {"goal": ReorderGoals, "milestone": ReorderMilestones, "task": ReorderTasks},
    "close": {"goal or milestone": CloseWork, "task": CloseTask},
}
BACKLOG: dict[str, dict[str, type[WriteInput]]] = {
    "add": {"": AddBacklog},
    "set": {"": SetBacklog},
    "move": {"": MoveBacklog},
    "reorder": {"": ReorderBacklog},
    "close": {"": CloseBacklog},
    "pick_up": {"goal": PickUpGoal, "milestone": PickUpMilestone, "task": PickUpTask},
}


def inferred_kind(item: dict[str, object]) -> Kind | None:
    identifier = item.get("id")
    if "milestoneId" in item or (isinstance(identifier, str) and identifier.partition(".")[0].isdigit()):
        return "task"
    return "milestone" if "goalId" in item else None


def _fields(value: object) -> dict[str, object]:
    return value if isinstance(value, dict) else {}


def validate_write(group: Group, arguments: dict[str, object]) -> WriteInput:
    actions = GOALS if group == "goals" else BACKLOG
    action = arguments.get("action")
    item = _fields(arguments.get("item"))
    target = _fields(arguments.get("target"))
    kind = target.get("kind") or inferred_kind(item)
    problems: list[str] = []
    data = dict(arguments)
    if data.get("target") == {}:
        data.pop("target")
    if isinstance(data.get("item"), dict):
        ignored = DERIVED | ASSIGNED if action == "add" else DERIVED
        data["item"] = {key: value for key, value in item.items() if key not in ignored}
    if action == "move" and item.get("status") == "dropped" and not (isinstance(arguments.get("why"), str) and str(arguments["why"]).strip()):
        problems.append("a reason is required; send nonblank why when dropping")
    if not isinstance(action, str) or action not in actions:
        problems.append(f"action: send one of {', '.join(actions)}")
        model = WriteInput
        data = {key: value for key, value in data.items() if key in WriteInput.model_fields and key != "action"} | {"action": ""}
    elif action == "close" and group == "goals":
        model = CloseTask if kind == "task" else CloseWork
        if model is CloseWork and "target" not in data:
            data["target"] = {}
    elif action == "move" and group == "goals" and kind == "milestone" and target.get("goalId") is not None and "status" not in item:
        model = ReparentMilestone
    else:
        choices = actions[action]
        if "" in choices:
            model = choices[""]
        elif isinstance(target_kind := target.get("kind"), str) and target_kind in choices:
            model = choices[target_kind]
        else:
            problems.append("target.kind: send goal, milestone or task")
            model = choices["goal"]
            data["target"] = {**target, "kind": "goal"}
    result = None
    try:
        result = model.model_validate(data, strict=True)
    except ValidationError as error:
        for issue in error.errors(include_url=False, include_input=False):
            path = ".".join(map(str, issue["loc"]))
            message = issue["msg"]
            if issue["type"] == "missing":
                message = "required; send this field"
            elif issue["type"] == "extra_forbidden":
                message = "not accepted; omit this field"
            problems.append(f"{path}: {message}")
    if problems:
        raise StrategyError("Input validation error:\n" + "\n".join(problems))
    assert result is not None
    return result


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
            return {**_compact(choices[0], definitions), **({"description": node["description"]} if "description" in node else {})}
    return {key: _compact(value, definitions) for key, value in node.items() if key not in {"title", "default"} or isinstance(value, dict)}


def _names(schema: Schema) -> str:
    return ",".join(key if key in schema.get("required", []) else f"{key}?" for key in schema["properties"])


def input_schema(group: Group) -> Schema:
    actions = GOALS if group == "goals" else BACKLOG
    properties: Schema = {}
    instructions: list[str] = []
    for action, variants in actions.items():
        for kind, model in variants.items():
            schema = model.model_json_schema()
            fields = _compact(schema["properties"], schema.get("$defs", {}))
            parts = []
            for name, field in fields.items():
                if name in WriteInput.model_fields:
                    properties[name] = field
                    continue
                part = name if name in schema.get("required", []) else name + "?"
                if name in {"item", "target"}:
                    catalog = properties.setdefault(name, {"type": "object", "properties": {}})["properties"]
                    for key, value in field["properties"].items():
                        if key != "kind":
                            catalog[key] = value
                    if name == "target" or action == "add":
                        part += "(" + _names(field) + ")"
                else:
                    properties[name] = field
                parts.append(part)
            instructions.append(f"{action}{' ' + kind if kind else ''}: {' '.join(parts)}.")
    properties["action"] = {"type": "string", "enum": list(actions), "description": "? optional. " + " ".join(instructions)}
    properties["target"]["properties"]["kind"] = {"type": "string", "enum": list(get_args(Kind))}
    order = properties["target"]["properties"]["order"]
    order["description"] = "Unique IDs of open siblings. For tasks include every task number."
    if group == "goals":
        order["items"] = properties["item"]["properties"]["id"]
    properties["why"]["description"] = "Reason. Use nonblank text for close or drop."
    item = properties["item"]
    editable = ", ".join(name for name in item["properties"] if name not in FIXED | {"revision"})
    move_status = " (optional for milestone reparent)" if group == "goals" else ""
    item["description"] = (
        f"Existing: send id and revision. Move takes status{move_status}. Set edits {editable}. Echo other read fields unchanged. Add ignores service-assigned fields. Read decorations are ignored."
    )
    moves = MOVES["goal" if group == "goals" else "backlog"]
    transitions = "; ".join(f"{status} to {', '.join(destinations)}" for status, destinations in moves.items())
    move_notes = f"Move: {transitions}."
    if group == "goals":
        move_notes += (
            " Tasks have no paused status. Planned to done requires finished children. For waiting send waitingOn unless retaining the current reason. Dropping requires why. "
            "Use item parent IDs or target.kind to resolve ambiguity. Target parent IDs must agree. For a milestone move, target.goalId names the destination. "
            f"Close requires {' or '.join(CLOSABLE)}."
        )
    item["properties"]["status"]["description"] = move_notes
    if group == "goals":
        item["properties"]["stage"]["description"] = "Set on active, waiting or paused milestones. Null clears it."
        item["properties"]["external"]["description"] = "Goals and milestones. Null clears it in set."
    for name in ("external", "stage"):
        if name in item["properties"]:
            field = item["properties"][name]
            description = field.pop("description", "Null clears it in set.")
            item["properties"][name] = {"anyOf": [field, {"type": "null"}], "description": description}
    # Actions share the same flat wire shape. The catalog gives types for tools and the shell;
    # the action descriptions give required/optional fields from the models that enforce them.
    base = WriteInput.model_json_schema()
    return {"type": "object", "properties": properties, "required": base["required"], "additionalProperties": False}
