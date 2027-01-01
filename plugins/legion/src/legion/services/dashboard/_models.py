from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from legion.core._strategy_models import (
    BacklogItem,
    BacklogStatus,
    GoalList,
    Milestone,
)
from legion.services.artifacts._project_docs import ProjectDocuments
from legion.services.dispatch._journal import RunKind
from legion.services.dispatch._run_state import RunState
from legion.services.post.letters import InboxRow
from legion.services.strategy._read import ArtifactUser, ClosedList, MilestoneHistory

type ProblemPlace = Literal["runs", "sessions", "guardians", "projects", "letters", "guardian", "project"]


class DashboardConversation(BaseModel):
    id: str
    session: str
    title: str | None
    account: str
    tool: str = Field(exclude=True)
    last_activity: datetime
    projects: list[Path]
    launch: str = Field("", exclude=True)  # Its launch ID stays private.
    window: bool = False  # A window that legion opened and that is still open.
    working: bool | None = None  # A turn runs or has ended. None: the hooks have not said.
    story: str | None = None
    story_at: datetime | None = None
    members: list[str] = Field(default_factory=list)  # The runs under work that this window started.


class DashboardGuardian(BaseModel):
    id: str
    name: str
    conversations: list[DashboardConversation]


class DashboardProject(BaseModel):
    id: str
    path: Path
    name: str
    under_work: bool | None  # None when a damaged record may hide its work.
    goal: str | None
    milestone: str | None
    letters: int | None  # None without the service.


class DashboardRun(BaseModel):
    id: str
    guardian: str
    project: Path | None
    task_key: str | None
    title: str
    kind: RunKind | None = Field(None, exclude=True)
    intent: str | None
    account: str
    model: str | None = None
    effort: str | None = None
    tool: str = Field(exclude=True)
    state: RunState
    requested: datetime
    started: datetime | None
    ended: datetime | None
    expected_minutes: int | None


class DashboardProblem(BaseModel):
    about: ProblemPlace
    id: str | None = None  # The Guardian or the project it stands at.
    message: str
    fix: str | None = None
    roadmap: bool = Field(default=False, exclude=True)


class DashboardLetter(BaseModel):
    id: str
    project: str | None
    guardian: str | None
    sender: str
    saved_at: float
    reason: str
    first_line: str
    start: str | None = None  # The start of its text. None when it was not read.
    more: bool = False  # The text goes on after the start.


class DashboardNeed(BaseModel):
    id: str
    session: str
    guardian: str
    project: str | None
    text: str
    details: str
    link: str | None
    confirmed: datetime  # When the session last saved its handoff.
    chat_closed: bool
    older: bool  # Not confirmed for so long that it leaves the count.
    answers: list[str] = Field(default_factory=list)


class DashboardBacklogItem(BaseModel):
    status: BacklogStatus
    id: str
    title: str
    reason: str


class ProjectDetails(BaseModel):
    id: str
    roadmap: GoalList
    milestones_in_work: list[tuple[Milestone, bool]] = Field(exclude=True)
    letters: list[InboxRow] | None
    backlog: int
    backlog_items: list[DashboardBacklogItem]
    goals_in_work: list[str]
    current_milestones: dict[str, Milestone] = Field(exclude=True)
    milestone_history: dict[str, MilestoneHistory]
    history_count: int | None = Field(default=None, exclude_if=lambda value: value is None)
    artifact_uses: dict[str, list[ArtifactUser]] = Field(default_factory=dict, exclude=True)
    history: ClosedList | None = Field(default=None, exclude=True)
    backlog_problems: list[str] = Field(default_factory=list, exclude=True)
    opened_backlog: BacklogItem | None = Field(default=None, exclude=True)
    opened_words: dict[str, str] = Field(default_factory=dict, exclude=True)
    opened_work: str = Field(default="", exclude=True)


class Dashboard(BaseModel):
    read_at: datetime
    guardians: list[DashboardGuardian]
    projects: list[DashboardProject]
    letters: list[DashboardLetter] | None
    needs: list[DashboardNeed]
    runs: list[DashboardRun] | None
    problems: list[DashboardProblem]
    known: bool = Field(exclude=True)  # Whether every run and conversation could be read. Without it nothing is called quiet.
    artifact_owner: str = Field(default="", exclude=True)
    artifacts: dict[str, object] = Field(default_factory=dict, exclude=True)
    artifact_file: tuple[str, str | None, str | None] | None = Field(default=None, exclude=True)
    project_documents: ProjectDocuments | None = Field(default=None, exclude=True)
    # Only when one project was asked for.
    project: ProjectDetails | None = Field(default=None, exclude_if=lambda value: value is None)

    @property
    def work_problems(self) -> list[DashboardProblem]:
        seen_roadmaps: set[str | None] = set()
        shown = []
        for problem in self.problems:
            if problem.about == "guardian":
                continue
            if not problem.roadmap:
                shown.append(problem)
            elif problem.id not in seen_roadmaps:
                seen_roadmaps.add(problem.id)
                shown.append(DashboardProblem(about="project", id=problem.id, message="The roadmap has damaged files. Ask your Guardian."))
        return shown
