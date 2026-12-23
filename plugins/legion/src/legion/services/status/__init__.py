import shutil
from contextlib import suppress
from pathlib import Path
from typing import Literal, Optional

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
)

from legion.services.dispatch import DispatchError, read_dispatches, read_recent_dispatches
from legion.services.repository._repository import (
    PROJECT_FILE,
    RepositoryError,
    RepositoryMode,
    code_root,
    read_guardian,
    repository_mode,
    calling_guardian,
)
from legion.services.installation import _knowledge_hub, _tool_install, _uv_tool
from legion.services.strategy import (
    StrategyError,
    StrategySummary,
    newest_tag,
    summary,
)
from legion.services.lifecycle import _targets
from legion.core._plugin import DEFAULT_SOURCE
from legion.core._stop_event import running_members
from legion.services.lifecycle._catalog import load_catalog
from legion.core._guardian_store import GUARDIAN_FOLDER_FIX, list_guardians
from legion.core._home import (
    guardian_profile,
    legion_home,
    owner_path_safe,
    resolve_directory,
    same_path,
    settings_path,
)
from legion.core._session import Session
from legion.core._session_handoff import HandoffState, read_handoff
from legion.core._session_store import list_sessions
from legion.services.status._status_session import StatusSession
from legion.core._settings_models import (
    Agent,
    ChannelDescriptor,
    PersonalisationSettings,
    Placement,
    ToolDescriptor,
    placement,
    ssh_alias,
)
from legion.services.dispatch._security import SecurityError, container_folder, login_file_present
from legion.services.workers._ssh import WorkerNeedsDeployError, require_system
from legion.core._validate import (
    DESCRIPTOR_PROBLEM,
    OLD_CHANNEL_FIX,
    Problem,
    check_text,
    finding,
    read_text,
    project_problems,
    settings_reference_problems,
    validation_descriptors,
)


class SettingsState(BaseModel):
    model_config = ConfigDict(frozen=True)

    state: Literal["ok", "missing", "unreadable", "invalid", "outdated"]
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
    guardian: Optional[str] = None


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


def repository_status(repo: Path) -> RepositoryStatus:
    mode = repository_mode(repo)
    if mode == "none":
        return RepositoryStatus()
    return RepositoryStatus(mode=mode)


def _newest_tag(repo: Path, warnings: list[str]) -> Optional[str]:
    try:
        return newest_tag(repo)
    except (OSError, StrategyError) as error:
        warnings.append(str(error))
    except UnicodeDecodeError:
        warnings.append("The newest tag is unavailable: the .git marker file is not readable text.")
    return None


def _channel_token_warnings(home: Path, settings: PersonalisationSettings | None, tools: list[ToolDescriptor], channels: list[ChannelDescriptor]) -> list[str]:
    config_dirs: dict[str, list[Path]] = {}
    for tool in tools:
        if folder := _targets.default_folder(home, tool):
            config_dirs.setdefault(tool.id, []).append(folder)
    if settings is not None:
        for agent in settings.agents:
            if placement(agent) == "local":
                config_dirs.setdefault(agent.tool, []).append(_targets.account_folder(home, agent))
    seen: set[str] = set()
    warnings = []
    for channel in channels:
        for tool_id, state in channel.states.items():
            for config in config_dirs.get(tool_id, []):
                folder = config / state.folder
                token = folder / state.token_file
                if token.is_file() and (key := _targets.folder_key(folder)) not in seen:
                    seen.add(key)
                    warnings.append(f"{token} holds a bot token outside Legion's channel folders. A second poller can steal messages. Move it into ~/.legion/channels/{channel.id}/<id>/ or delete it.")
    return warnings


def dispatch_status(repo: Path, home: Path, warnings: list[str]) -> list[DispatchStatus]:
    try:
        rows = read_dispatches(home, repo=repo, include_finished=True)
    except (OSError, ValueError, DispatchError) as error:
        warnings.append(str(error))
        return []
    return [DispatchStatus.model_validate(row, from_attributes=True) for row in rows]


def _recent_dispatch_status(repo: Path, home: Path, warnings: list[str]) -> list[RecentDispatchStatus]:
    try:
        return [RecentDispatchStatus.model_validate(row, from_attributes=True) for row in read_recent_dispatches(home, repo)]
    except (OSError, ValueError, DispatchError) as error:
        if str(error) not in warnings:
            warnings.append(str(error))
        return []


def _project_problems(repo: Path) -> list[Problem]:
    file = repo / PROJECT_FILE
    try:
        file.lstat()
    except FileNotFoundError:
        return []
    except OSError:
        return [finding("project.json cannot be accessed", "Give your login access to .legion/configuration/project.json and its parent folders")]
    if not owner_path_safe(file, repo):
        return [finding("project.json is reached through a link", "Replace the linked file or folder with a real copy at the same path")]
    return project_problems(file)


def read_settings_state(home: Path) -> tuple[SettingsState, PersonalisationSettings | None, list[Problem]]:
    file = settings_path(home)
    settings = None
    state: Literal["ok", "missing", "unreadable", "invalid", "outdated"] = "ok"
    problems: list[Problem] = []
    try:
        text = read_text(file)
    except FileNotFoundError:
        state = "missing"
    except OSError:
        state = "unreadable"
        problems.append(finding("personalisation.json cannot be read", "Put a readable settings file at this path. Move any directory at that path aside first"))
    except UnicodeError:
        state = "invalid"
        problems.append(finding("personalisation.json has an unreadable text encoding", "Open the file with its original encoding and save it as UTF-8"))
    else:
        settings, problems = check_text(PersonalisationSettings, text, references=False)
        if problems:
            state = "outdated" if problems[0]["fix"] == OLD_CHANNEL_FIX else "invalid"
    return SettingsState(state=state, path=str(file)), settings, problems


def _container_login_file(home: Path, agent: Agent, settings: PersonalisationSettings, tool: ToolDescriptor | None) -> bool | None:
    if tool is None or not (filename := tool.login_files.get("ready")):
        return None
    try:
        return login_file_present(container_folder(home, agent, settings), filename)
    except (SecurityError, OSError):
        return None


def _guardian_profiles(home: Path, problems: list[Problem]) -> list[str]:
    try:
        listing = list_guardians(home)
    except (OSError, ValueError) as error:
        problems.append(finding(" ".join(str(error).split()), GUARDIAN_FOLDER_FIX))
        return []
    problems.extend(listing.problems.values())
    return list(listing.guardians)


def _channel_status(
    home: Path, settings: PersonalisationSettings | None, guardians: list[str], problems: list[Problem], kinds: list[ChannelDescriptor] | None, *, show_rows: bool
) -> list[ChannelStatus]:
    if settings is None:
        return []
    support = {kind.id: list(kind.tools) for kind in kinds or []}
    channels = []
    for index, channel in enumerate(settings.channels):
        known = channel.guardian in guardians
        if not known:
            # Keep bindings to a known Guardian whose profile needs repair.
            with suppress(OSError, ValueError):
                known = guardian_profile(home, channel.guardian).parent.is_dir()
            owner = "no usable Guardian profile"
            fix = f"Set guardian to the ID of an existing Guardian, or run legion channel remove --id {channel.id}"
            if known:
                owner = f"Guardian {channel.guardian} has no usable profile"
                fix = "Restore this Guardian's profile.md"
            problems.append(finding(f"personalisation.json channels[{index}].guardian (channel {channel.id}): {owner}", fix))
        if show_rows and known:
            kind = channel.kind if kinds is not None else "unknown"
            channels.append(ChannelStatus(id=channel.id, kind=kind, guardian=channel.guardian, tools=support.get(kind, [])))
    return channels


def _account_status(home: Path, settings: PersonalisationSettings | None, tools: list[ToolDescriptor]) -> tuple[list[AccountStatus], list[str]]:
    accounts: list[AccountStatus] = []
    missing_wiki: list[str] = []
    if settings is None:
        return accounts, missing_wiki
    descriptors = {tool.id: tool for tool in tools}
    platform = _tool_install.current_platform()
    pin = load_catalog(DEFAULT_SOURCE, "release").wiki if settings.knowledge_enabled and tools else None
    for agent in settings.agents:
        kind = placement(agent)
        tool = descriptors.get(agent.tool)
        name = tool.id if tool else "unknown"
        if kind == "ssh":
            accounts.append(AccountStatus(id=agent.id, tool=name, placement=kind, worker=ssh_alias(agent)))
        elif kind == "container":
            ready = _container_login_file(home, agent, settings, tool)
            accounts.append(AccountStatus(id=agent.id, tool=name, placement=kind, config_dir=agent.config_dir if tool else None, login_file_present=ready))
        elif tool is not None:
            config = _targets.account_folder(home, agent)
            version = _targets.installed_version(config, tool)
            if settings.knowledge_enabled and not _targets.is_default_folder(home, tool, config) and (pin is None or _targets.installed_version(config, tool, pin) is None):
                missing_wiki.append(agent.id)
            login = None
            if agent.provider is None and (filename := tool.login_files.get("ready")):
                login = login_file_present(config, filename)
                if login is False and platform not in tool.local_login_file_only_on:
                    login = None
            accounts.append(AccountStatus(id=agent.id, tool=name, config_dir=agent.config_dir, legion_version=version, local_login_file_present=login, can_lead=tool.can_lead(kind)))
        else:
            accounts.append(AccountStatus(id=agent.id, tool=name))
    return accounts, missing_wiki


def _repository_handoff(home: Path, folder: Path, guardian: str | None, session_id: str, sessions: list[Session], warnings: list[str]) -> HandoffState | None:
    if not session_id and guardian:
        session_id = next((row.id for row in sessions if row.guardian == guardian and same_path(resolve_directory(row.folder), folder)), "")
    if not session_id:
        return None
    part = read_handoff(home, session_id)
    if part.state in {"damaged", "unreadable"}:
        warnings.append(part.message)
    return part.state


def status(repo: Path, home: Optional[Path] = None, *, check_uv: bool = True) -> StatusReport:
    home = legion_home(home)
    settings_state, parsed_settings, problems = read_settings_state(home)
    tools, kinds = validation_descriptors()
    if tools is None or kinds is None:
        problems.append(DESCRIPTOR_PROBLEM)
    if parsed_settings is not None and (findings := settings_reference_problems(parsed_settings, tools, kinds)):
        settings_state = SettingsState(state="invalid", path=settings_state.path)
        problems.extend({**problem, "problem": f"personalisation.json: {problem['problem']}"} for problem in findings)
    # Invalid fields can contain misplaced secrets. Inventory uses verified settings.
    settings = parsed_settings if settings_state.state == "ok" else None
    if settings is not None:
        for worker in settings.workers or []:
            try:
                require_system(worker.id, worker.os)
            except WorkerNeedsDeployError as error:
                problems.append(finding(error.problem, error.fix))
    warnings = []
    accounts, missing_wiki = _account_status(home, settings, tools or [])
    if accounts:
        running = running_members(home)
        accounts = [account.model_copy(update={"running": running[account.tool, account.id]}) for account in accounts]
    knowledge = settings.knowledge_enabled if settings else None
    outlanders = [
        OutlanderStatus(tool=tool.id, config_dir=str(target[0]), legion_version=_targets.installed_version(target[0], tool))
        for tool in tools or []
        if (target := _targets.outlander(home, tool)) is not None
    ]
    warnings.extend(_channel_token_warnings(home, settings if tools is not None else None, tools or [], kinds or []))
    handover_failure = _uv_tool.handover_failure(home)
    if handover_failure:
        warnings.append(handover_failure)
    uv = _uv_tool.find_uv() if check_uv else None
    version = _uv_tool.installed_version(uv) if uv is not None else None
    if uv is not None and version is not None and (notice := _uv_tool.path_notice(uv, version)):
        warnings.append(notice)
    repository = repository_status(repo)
    guardians = _guardian_profiles(home, problems)
    channels = _channel_status(home, parsed_settings, guardians, problems, kinds, show_rows=settings is not None)
    if repository.mode != "none":
        guardian = None
        try:
            guardian = read_guardian(repo, home) if guardians else None
        except (OSError, RepositoryError) as error:
            warnings.append(str(error))
        repository = repository.model_copy(update={"newest_tag": _newest_tag(repo, warnings), "guardian": guardian})
    dispatch_repo = repo
    if shutil.which("git") is not None:
        with suppress(OSError, RepositoryError):
            dispatch_repo = code_root(repo)
    caller = ""
    with suppress(RepositoryError):
        caller = calling_guardian(home).session_id
    sessions = list_sessions(home, warnings.append) if guardians else []
    repository = repository.model_copy(update={"handoff": _repository_handoff(home, resolve_directory(dispatch_repo), repository.guardian, caller, sessions, warnings)})
    activity: dict[str, list[StatusSession]] = {guardian: [] for guardian in guardians}
    visible = [session for session in sessions if session.guardian in activity]
    preview = visible[:5]
    for session in preview:
        activity[session.guardian].append(StatusSession(id=session.id, repository=str(session.folder), last_activity=session.last_activity))
    guardian_status = [GuardianStatus(id=guardian, sessions=rows) for guardian, rows in activity.items()]
    problems.extend(_project_problems(dispatch_repo))
    return StatusReport(
        settings=settings_state,
        accounts=accounts,
        outlanders=outlanders,
        channels=channels,
        guardians=guardian_status,
        more_sessions=len(visible) - len(preview),
        repository=repository,
        knowledge=KnowledgeStatus(
            state="on" if knowledge else "off" if knowledge is False else "not asked",
            hub=_knowledge_hub.hub_status(home) if knowledge else None,
            hub_repository=_knowledge_hub.is_repository(home) if knowledge else None,
            missing_accounts=missing_wiki,
        ),
        strategy=summary(repo) if repository.mode != "none" else None,
        dispatches=dispatch_status(dispatch_repo, home, warnings),
        recent_dispatches=_recent_dispatch_status(dispatch_repo, home, warnings),
        problems=problems,
        warnings=warnings,
    )
