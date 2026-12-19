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
)
from legion.services.installation import _knowledge_hub, _uv_tool
from legion.services.strategy import (
    StrategyError,
    StrategySummary,
    newest_tag,
    summary,
)
from legion.services.lifecycle import _targets
from legion.core._plugin import DEFAULT_SOURCE, PackagedToolsError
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
    resolve_worker,
)
from legion.services.dispatch._security import SecurityError, container_folder, login_file_present
from legion.core._validate import (
    GUEST_FIX,
    INSTALL_FIX,
    OLD_CHANNEL_FIX,
    Problem,
    check_text,
    load_descriptors,
    read_text,
    project_problems,
)


class SettingsState(BaseModel):
    model_config = ConfigDict(frozen=True)

    state: Literal["ok", "missing", "unreadable", "invalid", "outdated"]
    path: str
    diagnostic: str | None = Field(default=None, exclude_if=lambda value: value is None)


class AccountStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    tool: str
    config_dir: str | None = None
    legion_version: str | None = None
    worker: str | None = None
    placement: Placement = "local"
    login_file_present: bool | None = None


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
    handoff: Optional[bool] = None
    guardian: Optional[str] = None


class GuardianStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    awake_in: Optional[str] = None
    channel: Optional[str] = None


class KnowledgeStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    state: Literal["on", "off", "declined"]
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


def _channel_token_warnings(home: Path, settings: PersonalisationSettings | None, *, verified: bool) -> list[str]:
    try:
        channels = load_descriptors(ChannelDescriptor, "channel.json")
        tools = load_descriptors(ToolDescriptor, "tool.json")
    except (OSError, ValueError):
        return []
    config_dirs: dict[str, list[tuple[Path, int | None]]] = {}
    for tool in tools:
        if folder := _targets.default_folder(home, tool):
            config_dirs.setdefault(tool.id, []).append((folder, None))
    if settings is not None:
        for index, agent in enumerate(settings.agents):
            if _targets.is_host_account(settings, agent):
                config_dirs.setdefault(agent.tool, []).append((_targets.account_folder(home, agent), index))
    seen: set[str] = set()
    warnings = []
    for channel in channels:
        for tool_id, state in channel.states.items():
            for config, index in config_dirs.get(tool_id, []):
                folder = config / state.folder
                token = folder / state.token_file
                if token.is_file() and (key := _targets.folder_key(folder)) not in seen:
                    seen.add(key)
                    location = str(token) if verified or index is None else f"The tool-default channel folder for personalisation.json agents[{index}]"
                    warnings.append(
                        f"{location} holds a bot token outside Legion's channel folders. A second poller can steal messages. Move it into ~/.legion/channels/{channel.id}/<id>/ or delete it."
                    )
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
        return [{"problem": "project.json cannot be accessed", "fix": "Restore access to .legion/configuration/project.json"}]
    if not owner_path_safe(file, repo):
        return [{"problem": "project.json is reached through a link", "fix": "Use a real file and folders for .legion/configuration/project.json"}]
    return project_problems(file)


def read_settings_state(home: Path, *, references: bool = False) -> tuple[SettingsState, PersonalisationSettings | None, list[Problem]]:
    file = settings_path(home)
    settings = None
    diagnostic = None
    state: Literal["ok", "missing", "unreadable", "invalid", "outdated"] = "ok"
    problems: list[Problem] = []
    try:
        text = read_text(file)
    except FileNotFoundError:
        state = "missing"
    except OSError:
        state = "unreadable"
        problems.append({"problem": "personalisation.json cannot be read", "fix": "Restore access to personalisation.json"})
    except ValueError:
        state = "invalid"
        problems.append({"problem": "personalisation.json has an unreadable text encoding", "fix": "Save personalisation.json as UTF-8"})
    else:
        settings, problems = check_text(PersonalisationSettings, text, references=references)
        if problems:
            state = "outdated" if problems[0]["fix"] == OLD_CHANNEL_FIX else "invalid"
            if any(item["fix"] == GUEST_FIX for item in problems):
                diagnostic = f"{GUEST_FIX}."
    return SettingsState(state=state, path=str(file), diagnostic=diagnostic), settings, problems


def _container_login_file(home: Path, agent: Agent, settings: PersonalisationSettings, tool: ToolDescriptor | None) -> bool | None:
    if tool is None or (filename := tool.login_files.get("ready")) is None:
        return None
    try:
        return login_file_present(container_folder(home, agent, settings), filename)
    except (SecurityError, OSError):
        return False


def _guardian_profiles(home: Path, problems: list[Problem]) -> list[str]:
    try:
        guardians, issues = scan_guardians(home)
    except (OSError, ValueError) as error:
        problems.append({"problem": " ".join(str(error).split()), "fix": "Use a readable .legion/guardians folder without links"})
        return []
    for issue in issues:
        fix = INSTALL_FIX if issue.endswith("/profile.md is missing") else "Use a real Guardian folder with a lowercase ID and a real profile.md"
        problems.append({"problem": " ".join(issue.split()), "fix": fix})
    return guardians


def _channel_status(home: Path, settings: PersonalisationSettings | None, guardians: list[str], problems: list[Problem]) -> list[ChannelStatus]:
    if settings is None:
        return []
    support = {}
    with suppress(OSError, ValueError):
        support = {kind.id: list(kind.tools) for kind in load_descriptors(ChannelDescriptor, "channel.json")}
    channels = []
    for index, channel in enumerate(settings.channels):
        if channel.guardian not in guardians:
            problems.append(
                {
                    "problem": f"personalisation.json channels[{index}].guardian: no usable Guardian profile",
                    "fix": "Choose a Guardian with a usable profile.md",
                }
            )
            # Keep bindings to a known Guardian whose profile needs repair.
            try:
                if not guardian_profile(home, channel.guardian).parent.is_dir():
                    continue
            except (OSError, ValueError):
                continue
        channels.append(ChannelStatus(id=channel.id, kind=channel.kind, guardian=channel.guardian, tools=support.get(channel.kind, [])))
    return channels


def status(repo: Path, home: Optional[Path] = None) -> StatusReport:
    home = legion_home(home)
    settings_state, parsed_settings, problems = read_settings_state(home, references=True)
    # Invalid fields can contain misplaced secrets. Inventory uses verified settings.
    settings = parsed_settings if settings_state.state == "ok" else None
    warnings = []
    try:
        tools = load_descriptors(ToolDescriptor, "tool.json")
    except PackagedToolsError as error:
        tools = []
        if parsed_settings is None:
            warnings.append(str(error))
    except (OSError, ValueError):
        tools = []
    accounts = []
    missing_wiki = []
    knowledge = settings.knowledge_enabled if settings else None
    pin = load_catalog(DEFAULT_SOURCE, "release").wiki if knowledge else None
    if settings is not None:
        for agent in settings.agents:
            worker = resolve_worker(settings, agent.worker)
            destination = worker.kind
            if destination == "ssh":
                accounts.append(AccountStatus(id=agent.id, tool=agent.tool, placement=destination, worker=worker.alias))
                continue
            matches = [tool for tool in tools if tool.id == agent.tool]
            tool = matches[0] if len(matches) == 1 else None
            if destination == "container":
                ready = _container_login_file(home, agent, settings, tool)
                accounts.append(AccountStatus(id=agent.id, tool=agent.tool, placement=destination, config_dir=agent.config_dir, login_file_present=ready))
                continue
            config = _targets.account_folder(home, agent)
            version = _targets.installed_version(config, tool) if tool else None
            if knowledge and (tool is None or (not _targets.is_default_folder(home, tool, config) and (pin is None or _targets.installed_version(config, tool, pin) is None))):
                missing_wiki.append(agent.id)
            accounts.append(AccountStatus(id=agent.id, tool=agent.tool, config_dir=agent.config_dir, legion_version=version))
    outlanders = [
        OutlanderStatus(tool=tool.id, config_dir=str(target[0]), legion_version=_targets.installed_version(target[0], tool)) for tool in tools if (target := _targets.outlander(home, tool)) is not None
    ]
    warnings.extend(_channel_token_warnings(home, parsed_settings, verified=settings is not None))
    handover_failure = _uv_tool.handover_failure(home)
    if handover_failure:
        warnings.append(handover_failure)
    uv = _uv_tool.find_uv()
    if uv is not None and _uv_tool.installed_version(uv) is not None and _uv_tool.path_missing(uv):
        warnings.append("The uv tool folder is missing from your PATH. Run legion setup to add it.")
    repository = repository_status(repo)
    guardians = _guardian_profiles(home, problems)
    channels = _channel_status(home, parsed_settings, guardians, problems)
    if repository.mode != "none":
        guardian = None
        try:
            guardian = read_guardian(repo, home) if guardians else None
        except (OSError, RepositoryError) as error:
            warnings.append(str(error))
        own = handoff_path(repo, guardian) if guardian is not None else None
        repository = repository.model_copy(update={"newest_tag": _newest_tag(repo, warnings), "guardian": guardian, "handoff": own is not None and owner_path_safe(own, repo) and own.is_file()})
    awake = {guardian: (key, launch_id) for guardian, key, launch_id in awake_launches(home)} if guardians else {}
    guardian_status = []
    for guardian in guardians:
        key, launch_id = awake.get(guardian, ("", ""))
        receipt = read_registered_guardian_launch(home, launch_id, guardian, key) if launch_id else None
        guardian_status.append(GuardianStatus(id=guardian, awake_in=str(receipt.repo) if receipt else None, channel=receipt.channel if receipt else None))
    dispatch_repo = repo
    if shutil.which("git") is not None:
        with suppress(OSError, RepositoryError):
            dispatch_repo = code_root(repo)
    problems.extend(_project_problems(dispatch_repo))
    return StatusReport(
        settings=settings_state,
        accounts=accounts,
        outlanders=outlanders,
        channels=channels if settings is not None else [],
        guardians=guardian_status,
        repository=repository,
        knowledge=KnowledgeStatus(
            state="on" if knowledge else "declined" if knowledge is False else "off",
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
