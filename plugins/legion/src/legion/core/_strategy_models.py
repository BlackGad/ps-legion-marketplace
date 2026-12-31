# Work items under .legion/state: goals, milestones, tasks and backlog items, and what the read commands print.
# Stored files hold only the fields of the item itself; children and order fields are filled in when an item is read.

from datetime import UTC, date, datetime
from typing import (
    Annotated,
    Literal,
    Optional,
    Union,
)

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    model_validator,
)
from pydantic.alias_generators import to_camel
from pydantic.json_schema import SkipJsonSchema

NO_GOAL = "20000101-000000-0000"
NO_MILESTONE = "20000101-000001-0000"
NO_GOAL_TITLE = "On its own"  # Stored title of the reserved goal record.
WITHOUT_A_GOAL = "Without a goal"
NO_MILESTONE_TITLE = "Small requests"

TITLE_LIMIT = 60
TIMESTAMP_ID_PATTERN = r"\d{8}-\d{6}-[0-9a-f]{4}"
TASK_NUMBER_PATTERN = r"[1-9][0-9]*(\.[1-9][0-9]*)*"


def _timestamp_id(value: str) -> str:
    try:
        datetime.strptime(value[:15], "%Y%m%d-%H%M%S").replace(tzinfo=UTC)
    except ValueError:
        raise ValueError("the id must start with a UTC date and time") from None
    return value


# Goals, milestones and backlog items: UTC YYYYMMDD-HHMMSS, a hyphen and four lowercase hex digits.
TimestampId = Annotated[str, Field(pattern=f"^{TIMESTAMP_ID_PATTERN}$"), AfterValidator(_timestamp_id)]
# A task keeps its plan number: 1, 2, 2.1.
TaskNumber = Annotated[str, Field(pattern=f"^{TASK_NUMBER_PATTERN}$")]
TaskKey = Annotated[str, Field(pattern=f"^{TIMESTAMP_ID_PATTERN}/{TASK_NUMBER_PATTERN}$"), AfterValidator(_timestamp_id)]
# One line with at least one visible character.
Title = Annotated[str, Field(min_length=1, max_length=TITLE_LIMIT, pattern=r"^[^\r\n]*[^\s][^\r\n]*$")]
# The line separators recognized by str.splitlines().
_LINE_BREAKS = r"\n-\r\x1c-\x1e\x85\u2028\u2029"
_ONE_LINE = rf"^[^{_LINE_BREAKS}]*[^\s\x1c-\x1f][^{_LINE_BREAKS}]*$"
Description = Annotated[
    str,
    Field(
        min_length=1,
        max_length=200,
        pattern=_ONE_LINE,
        description="One plain line on what the item brings for a person reading the dashboard.",
    ),
]
PauseNote = Annotated[str, Field(max_length=200, pattern=_ONE_LINE, description="Say in one line where it stopped and what comes next.")]
Revision = Annotated[int, Field(ge=1)]
Words = Annotated[str, Field(min_length=1)]
# What came out of a finished item, or why it was dropped. Line breaks are allowed.
Result = Annotated[str, Field(min_length=1, max_length=1000, pattern=r"\S")]
UtcTime = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")]
# A change tag: 10 base36 characters, the local time in microseconds.
TAG_REGEX = r"[0-9a-z]{10}"
Tag = Annotated[str, Field(pattern=f"^{TAG_REGEX}$")]
# Project artifacts an item refers to, in the order given, each once.
ArtifactIds = Annotated[list[TimestampId], AfterValidator(lambda ids: list(dict.fromkeys(ids)))]

WorkStatus = Literal["planned", "active", "waiting", "paused", "done", "dropped"]
MilestoneStage = Literal[
    "Research",
    "Design questions",
    "Spec",
    "Plan draft",
    "Plan dry-run",
    "Rulings",
    "Tasks",
    "Milestone gate",
    "Gate fixes",
    "Performance check",
    "Playground",
    "Rethink",
    "Simplify",
    "Judge",
    "Reflect",
    "Close-out",
]
BacklogStatus = Literal["open", "planned"]


def _calendar_day(value: str) -> str:
    date.fromisoformat(value)
    return value


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", alias_generator=to_camel, populate_by_name=True)


class External(_Model):
    provider: Words
    id: Words
    url: Optional[Words] = None


class _Item(_Model):
    title: Title
    revision: Revision
    artifact_ids: ArtifactIds = Field(default_factory=list, exclude_if=lambda value: not value)

    # A waiting item needs a reason. A finished item can keep its last reason for history.
    @model_validator(mode="after")
    def _waiting_reason(self) -> "_Item":
        status = getattr(self, "status", None)
        reason = getattr(self, "waiting_on", None)
        if status == "waiting" and not (reason and reason.strip()):
            raise ValueError("waitingOn is required while waiting")
        if reason is not None and status not in ("waiting", "done", "dropped"):
            raise ValueError("waitingOn is only allowed on waiting or finished work")
        return self


# A goal, milestone or task: how it ended, and where a pause left it.
class _Work(_Item):
    result: Optional[Result] = Field(default=None, exclude_if=lambda value: value is None)
    finished_at: Optional[UtcTime] = Field(default=None, exclude_if=lambda value: value is None)
    pause_note: Optional[PauseNote] = Field(default=None, exclude_if=lambda value: value is None)
    paused_at: Optional[UtcTime] = Field(default=None, exclude_if=lambda value: value is None)

    # A stored record holds only itself: what lies inside is filled in on read, from its own files.
    @model_validator(mode="after")
    def _stored_record(self, info: ValidationInfo) -> "_Work":
        if (self.result or self.finished_at) and getattr(self, "status", None) not in ("done", "dropped"):
            raise ValueError("result and finishedAt belong to finished work")
        if (self.pause_note or self.paused_at) and getattr(self, "status", None) != "paused":
            raise ValueError("pauseNote and pausedAt belong to paused work")
        inside = [name for name in ("milestones", "milestone_order", "tasks", "task_order", "task_counts", "queue") if getattr(self, name, None) is not None]
        if info.context == "stored" and inside:
            raise ValueError(f"a stored record cannot hold {', '.join(inside)}")
        return self


class Task(_Work):
    id: TaskNumber
    description: Description | None = Field(default=None, exclude_if=lambda value: value is None)
    status: WorkStatus
    waiting_on: Optional[Words] = None
    from_backlog: Optional[TimestampId] = None
    goal_id: TimestampId
    milestone_id: TimestampId


class _ItemWithExternal(_Item):
    external: Optional[External] = None


class Milestone(_ItemWithExternal, _Work):
    id: TimestampId
    description: Description | None = Field(default=None, exclude_if=lambda value: value is None)
    status: WorkStatus
    stage: Optional[MilestoneStage] = None
    waiting_on: Optional[Words] = None
    from_backlog: Optional[TimestampId] = None
    goal_id: TimestampId
    last_number: Annotated[int, Field(strict=True, ge=0)] | None = Field(default=None, exclude_if=lambda value: value is None)
    # Filled in on read. None: not loaded here. []: loaded and empty.
    tasks: Optional[list[Task]] = None
    task_order: Optional[list[TaskNumber]] = None
    task_counts: Optional[dict[str, int]] = Field(default=None, exclude_if=lambda value: value is None)
    # Show only: done, dropped, current, 1, 2 for the order after the current one, or - when not ordered.
    queue: Optional[str] = None

    @model_validator(mode="after")
    def _stage_status(self) -> "Milestone":
        if (self.last_number is not None) != ((self.id, self.goal_id) == (NO_MILESTONE, NO_GOAL)):
            raise ValueError("lastNumber is stored in the fixed milestone and nowhere else")
        if self.stage is not None and self.status in ("planned", "done", "dropped"):
            raise ValueError("stage is only allowed on active, waiting or paused milestones")
        return self


class Goal(_ItemWithExternal, _Work):
    id: TimestampId
    description: Description | None = Field(default=None, exclude_if=lambda value: value is None)
    status: WorkStatus
    waiting_on: Optional[Words] = None
    from_backlog: Optional[TimestampId] = None
    milestones: Optional[list[Milestone]] = None
    milestone_order: Optional[list[TimestampId]] = None


class BacklogItem(_ItemWithExternal):
    id: TimestampId
    status: BacklogStatus
    origin: Words
    reason: Words


# What an item became when it left the active state: one history file, or one row of an old yearly table.
class ClosedItem(_Model):
    id: str
    kind: Literal["goal", "milestone", "task", "backlog"]
    title: str
    date: Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$"), AfterValidator(_calendar_day)]
    outcome: str
    why: str
    parent: str = ""
    # Its own artifacts and those of everything that was inside.
    artifact_ids: ArtifactIds = Field(default_factory=list, exclude_if=lambda value: not value)
    # The full time, known from a history file only.
    closed: SkipJsonSchema[Optional[str]] = Field(default=None, exclude=True)
    # When work was finished. Unknown without a usable timestamp in the file.
    finished: SkipJsonSchema[Optional[datetime]] = Field(default=None, exclude=True)
    # What the history file holds inside the item, such as "5 tasks".
    inside: SkipJsonSchema[str] = Field(default="", exclude=True)
    # State-relative path of the history file, or of the note an old row links.
    file: Optional[str] = Field(default=None, exclude_if=lambda value: value is None)


# Reads of a tracked repository also say the tag of each state file read (`none`: the file does not exist) and whether
# an interrupted write blocks tags. Members and linked worktrees get no tags.
class _Tagged(_Model):
    tags: dict[str, Union[Tag, Literal["none"]]]
    interrupted: Optional[str]


# The work item an artifact hangs on; a task id is milestone ID/number.
class ArtifactOwner(_Model):
    kind: Literal["goal", "milestone", "task", "backlog"]
    id: str
    title: str


# An artifact as a read of one item names it: references only, never contents. A gone or damaged one is `missing`.
class ShownArtifact(_Model):
    id: str
    on: ArtifactOwner
    title: Optional[str] = Field(default=None, exclude_if=lambda value: value is None)
    description: Optional[str] = Field(default=None, exclude_if=lambda value: value is None)
    day: Optional[str] = Field(default=None, exclude_if=lambda value: value is None)
    folder: Optional[str] = Field(default=None, exclude_if=lambda value: value is None)
    files: Optional[list[str]] = Field(default=None, exclude_if=lambda value: value is None)
    missing: bool = Field(default=False, exclude_if=lambda value: not value)


# A read of one item: its artifacts and those above it, and the full path of its notes file.
class _Opened(_Tagged):
    artifacts: Optional[list[ShownArtifact]] = Field(default=None, exclude_if=lambda value: value is None)
    markdown: Optional[str] = Field(default=None, exclude_if=lambda value: value is None)


class GoalList(_Tagged):
    goals: list[Goal]
    goal_order: list[TimestampId]
    milestones: list[Milestone]
    tasks: list[Task]
    counts: dict[str, int]
    closed: list[ClosedItem]
    problems: list[str]


class GoalShow(_Opened):
    goal: Optional[Goal]
    closed: Optional[ClosedItem]
    counts: dict[str, int]
    problems: list[str]


class BacklogList(_Opened):
    items: list[BacklogItem]
    order: list[TimestampId]
    counts: dict[str, int]
    closed: list[ClosedItem]
    problems: list[str]


# One change in the activity log; `by` is empty when no Guardian is known or the change was made outside Legion.
class ActivityEntry(BaseModel):
    tag: Tag
    by: str
    what: str
    files: list[str]


class ActivityLog(_Model):
    entries: list[ActivityEntry]
    interrupted: Optional[str]
