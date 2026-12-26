from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from legion.core._strategy_models import GoalList
from legion.services.dispatch._run_state import RunState
from legion.services.post.letters import InboxRow

type ProblemPlace = Literal["runs", "sessions", "guardians", "projects", "letters", "guardian", "project"]


class DashboardConversation(BaseModel):
    id: str
    session: str
    title: str | None
    account: str
    tool: str = Field(exclude=True)
    last_activity: datetime
    projects: list[Path]


class DashboardGuardian(BaseModel):
    id: str
    name: str
    conversations: list[DashboardConversation]


class DashboardProject(BaseModel):
    id: str
    path: Path
    name: str
    # None while the runs or the letters cannot be read.
    under_work: bool | None
    goal: str | None
    milestone: str | None
    letters: int | None


class DashboardRun(BaseModel):
    id: str
    guardian: str
    project: Path | None
    task_key: str | None
    title: str
    intent: str | None
    account: str
    tool: str = Field(exclude=True)
    review: bool
    state: RunState
    started: datetime | None
    ended: datetime | None
    expected_minutes: int | None


class DashboardProblem(BaseModel):
    about: ProblemPlace
    id: str | None = None  # The Guardian or the project it stands at.
    message: str
    fix: str | None = None


class ProjectDetails(BaseModel):
    id: str
    roadmap: GoalList
    letters: list[InboxRow] | None
    backlog: int


class Dashboard(BaseModel):
    read_at: datetime
    guardians: list[DashboardGuardian]
    projects: list[DashboardProject]
    runs: list[DashboardRun] | None
    problems: list[DashboardProblem]
    # Only when one project was asked for.
    project: ProjectDetails | None = Field(default=None, exclude_if=lambda value: value is None)
