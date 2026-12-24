from typing import Literal, Optional

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
)

from legion.core._settings_models import (
    Placement,
)
from legion.core._validate import (
    Problem,
)
from legion.services.repository._repository import (
    RepositoryMode,
)
from legion.services.sessions._session_handoff import HandoffState
from legion.services.status._status_session import StatusSession
from legion.services.strategy import (
    StrategySummary,
)


class SettingsState(BaseModel):
    model_config = ConfigDict(frozen=True)

    state: Literal["ok", "missing", "unreadable", "invalid"]
    path: str


class AccountStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    tool: str
    config_dir: str | None = None
    legion_version: str | None = None
    worker: str | None = None
    placement: Placement = "local"
    login_file_present: bool | None = None
    local_login_file_present: bool | None = Field(default=None, exclude=True)
    can_lead: bool = Field(default=False, exclude=True)
    running: int = Field(default=0, exclude=True)


class OutlanderStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    tool: str
    config_dir: str
    legion_version: Optional[str]


class ChannelStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    kind: str
    guardian: str
    tools: list[str]


class RepositoryStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    mode: RepositoryMode = "none"
    newest_tag: Optional[str] = None
    handoff: HandoffState | None = None


class GuardianStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    sessions: list[StatusSession]


class KnowledgeStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    state: Literal["on", "off", "not asked"]
    hub: Optional[Literal["ready", "missing", "invalid"]] = None
    hub_repository: Optional[bool] = None
    missing_accounts: list[str]


class DispatchStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    task: str | None
    intent: str | None
    account: str
    mode: str
    state: str
    started: str | None
    report: str


class RecentDispatchStatus(DispatchStatus):
    ended: str


class StatusReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    settings: SettingsState
    accounts: list[AccountStatus]
    outlanders: list[OutlanderStatus]
    channels: list[ChannelStatus]
    guardians: list[GuardianStatus]
    more_sessions: int
    repository: RepositoryStatus
    knowledge: KnowledgeStatus
    strategy: Optional[StrategySummary] = None
    dispatches: list[DispatchStatus]
    recent_dispatches: list[RecentDispatchStatus]
    problems: list[Problem]
    warnings: list[str]
