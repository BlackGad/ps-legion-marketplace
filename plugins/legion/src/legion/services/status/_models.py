from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field

from legion.core._settings_models import Placement, WorkerSystem
from legion.services.post.channels import ChannelHealth


class IssueCode(StrEnum):
    CHECK_FAILED = "check.failed"
    SETTINGS_INVALID = "settings.invalid"
    SETTINGS_RETIRED = "settings.retired"
    DESCRIPTORS_INVALID = "descriptors.invalid"
    GUARDIAN_INVALID = "guardian.invalid"
    GUARDIAN_NEEDS_DUTY = "guardian.needs_duty"
    HANDOVER_FAILED = "version.handover_failed"
    REMOVAL_FAILED = "version.removal_failed"
    COMMAND_NOT_ON_PATH = "command.not_on_path"
    SERVICE_STOPPED = "service.stopped"
    SERVICE_OUTDATED = "service.outdated"
    SERVICE_PORT_UNAVAILABLE = "service.port_unavailable"
    POST_UNAVAILABLE = "post.unavailable"
    KNOWLEDGE_UNAVAILABLE = "knowledge.unavailable"
    ACCOUNT_SIGNED_OUT = "account.signed_out"
    CHANNEL_CONNECTION = "channel.connection"
    CONTAINER_ENGINE_UNAVAILABLE = "container.engine_unavailable"
    WORKER_NEEDS_DEPLOY = "worker.needs_deploy"


class Fix(BaseModel, frozen=True):
    command: str | None
    needs_person: bool


class Issue(BaseModel, frozen=True):
    code: IssueCode
    item: str
    message: str
    fix: Fix | None = None


class SettingsState(BaseModel, frozen=True):
    state: Literal["ok", "missing", "unreadable", "invalid"]
    path: str


class AccountStatus(BaseModel, frozen=True):
    id: str
    tool: str
    config_dir: str | None = None
    legion_version: str | None = None
    worker: str | None = None
    placement: Placement = "local"
    login_file_present: bool | None = None
    can_lead: bool = Field(default=False, exclude=True)


class WorkerStatus(BaseModel, frozen=True):
    id: str
    system: WorkerSystem | None = None
    legion_version: str | None = None


class ServiceStatus(BaseModel, frozen=True):
    state: Literal["running", "stopped", "unavailable", "unknown"] = "unknown"
    started_at: datetime | None = None
    version: str | None = None


class ServiceReading(BaseModel, frozen=True):
    service: ServiceStatus
    login_start_available: bool = True
    post_available: bool | None = None
    post_error: str | None = None
    message: str = ""
    channels: list[ChannelHealth] | None = None
    port_warning: str | None = None


class KnowledgeStatus(BaseModel, frozen=True):
    state: Literal["on", "off", "not asked", "unknown"]
    hub: Literal["ready", "missing", "invalid"] | None = None
    hub_repository: bool | None = None
    missing_accounts: list[str] = Field(default_factory=list)


class LegionStatus(BaseModel, frozen=True):
    version: str | None
    service: ServiceStatus
    post: str
    knowledge: KnowledgeStatus
    folder: str


class ContainerStatus(BaseModel, frozen=True):
    state: Literal["running", "not running", "not available"]


class Proof(BaseModel, frozen=True):
    name: str
    works: bool
    problem: str | None = None
    fix: str | None = None


class StatusReport(BaseModel, frozen=True):
    legion: LegionStatus
    accounts: list[AccountStatus]
    channels: list[ChannelHealth] = Field(default_factory=list)
    containers: ContainerStatus | None = None
    workers: list[WorkerStatus]
    issues: list[Issue]
    proofs: list[Proof] = Field(default_factory=list)
    show_setup: bool = Field(default=False, exclude=True)
