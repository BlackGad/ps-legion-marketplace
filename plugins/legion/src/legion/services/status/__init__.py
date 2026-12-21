import shutil
from contextlib import suppress
from pathlib import Path
from typing import Literal, Optional

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
)

from legion.services.channels import _channel
from legion.services.dispatch import DispatchError, read_dispatches, read_recent_dispatches
from legion.services.repository._repository import (
    PROJECT_FILE,
    RepositoryError,
    RepositoryMode,
    code_root,
    read_guardian,
    repository_mode,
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
from legion.services.lifecycle._catalog import load_catalog
from legion.core._home import (
    guardian_profile,
    handoff_path,
    legion_home,
    owner_path_safe,
    scan_guardians,
    settings_path,
)
from legion.core._launch_record import read_registered_guardian_launch
from legion.core._stop_event import awake_launches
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


class OutlanderStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    tool: str
    config_dir: str
    legion_version: Optional[str]


type HealthState = Literal["starting", "ready", "disconnected", "stale", "stopped"]


class TeamsReadiness(BaseModel):
    model_config = ConfigDict(frozen=True)

    binding: Literal["ready", "unavailable"]
    extra: Literal["installed", "missing"]
    vault: Literal["unchecked"] = "unchecked"
    receiver_running: bool
    socket: HealthState


class ChannelStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    kind: str
    guardian: str
    tools: list[str]
    teams: TeamsReadiness | None = Field(default=None, exclude_if=lambda value: value is None)


class RepositoryStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    mode: RepositoryMode = "none"
    newest_tag: Optional[str] = None
    handoff: Optional[bool] = None
    guardian: Optional[str] = None


class GuardianStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    awake_in: Optional[str] = None
    channel: Optional[str] = None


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
            if state.token_file is None:
                continue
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


def _guardian_status(home: Path, guardians: list[str]) -> tuple[list[GuardianStatus], dict[tuple[str, str], str]]:
    awake = {guardian: (key, launch_id) for guardian, key, launch_id in awake_launches(home)} if guardians else {}
    rows = []
    active_channels = {}
    for guardian in guardians:
        key, launch_id = awake.get(guardian, ("", ""))
        receipt = read_registered_guardian_launch(home, launch_id, guardian, key) if launch_id else None
        if receipt and receipt.channel:
            active_channels[guardian, receipt.channel] = launch_id
        rows.append(GuardianStatus(id=guardian, awake_in=str(receipt.repo) if receipt else None, channel=receipt.channel if receipt else None))
    return rows, active_channels


def _container_login_file(home: Path, agent: Agent, settings: PersonalisationSettings, tool: ToolDescriptor | None) -> bool | None:
    if tool is None or not (filename := tool.login_files.get("ready")):
        return None
    try:
        return login_file_present(container_folder(home, agent, settings), filename)
    except (SecurityError, OSError):
        return None


def _guardian_profiles(home: Path, problems: list[Problem]) -> list[str]:
    try:
        guardians, issues = scan_guardians(home)
    except (OSError, ValueError) as error:
        problems.append(finding(" ".join(str(error).split()), "Use a readable .legion/guardians folder without links"))
        return []
    fix = (
        "Use a readable Guardian folder with a lowercase ID and replace links with real copies. Move a directory at profile.md aside and create profile.md with the Guardian's instructions if missing"
    )
    for issue in issues:
        problems.append(finding(" ".join(issue.split()), fix))
    return guardians


def _channel_status(
    home: Path, settings: PersonalisationSettings | None, guardians: list[str], problems: list[Problem], kinds: list[ChannelDescriptor] | None, *, active: dict[tuple[str, str], str], show_rows: bool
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
            provider = _channel.vault_provider(kind) if kinds is not None else None
            launch_id = active.get((channel.guardian, channel.id))
            readiness = provider.readiness(home, channel, launch_id) if provider and hasattr(provider, "readiness") else None
            channels.append(ChannelStatus(id=channel.id, kind=kind, guardian=channel.guardian, tools=support.get(kind, []), teams=readiness))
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


def status(repo: Path, home: Optional[Path] = None) -> StatusReport:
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
    warnings = []
    accounts, missing_wiki = _account_status(home, settings, tools or [])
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
    uv = _uv_tool.find_uv()
    version = _uv_tool.installed_version(uv) if uv is not None else None
    if uv is not None and version is not None and (notice := _uv_tool.path_notice(uv, version)):
        warnings.append(notice)
    repository = repository_status(repo)
    guardians = _guardian_profiles(home, problems)
    guardian_status, active_channels = _guardian_status(home, guardians)
    channels = _channel_status(home, parsed_settings, guardians, problems, kinds, active=active_channels, show_rows=settings is not None)
    if repository.mode != "none":
        guardian = None
        try:
            guardian = read_guardian(repo, home) if guardians else None
        except (OSError, RepositoryError) as error:
            warnings.append(str(error))
        own = handoff_path(repo, guardian) if guardian is not None else None
        repository = repository.model_copy(update={"newest_tag": _newest_tag(repo, warnings), "guardian": guardian, "handoff": own is not None and owner_path_safe(own, repo) and own.is_file()})
    dispatch_repo = repo
    if shutil.which("git") is not None:
        with suppress(OSError, RepositoryError):
            dispatch_repo = code_root(repo)
    problems.extend(_project_problems(dispatch_repo))
    return StatusReport(
        settings=settings_state,
        accounts=accounts,
        outlanders=outlanders,
        channels=channels,
        guardians=guardian_status,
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
