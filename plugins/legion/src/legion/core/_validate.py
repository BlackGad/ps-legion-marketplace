import json
import re
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any, TypedDict

from pydantic import (
    BaseModel,
    ValidationError,
)
from pydantic_core import ErrorDetails

from legion.core._skill_limits import load_limits
from legion.core._exchange_archive import EXCHANGE_TOOLS
from legion.core._home import (
    home_path,
    is_default_home,
    resolve_directory,
    same_path,
)
from legion.core._plugin import (
    NAME_PATTERN,
    PLUGIN_ROOT,
    UPDATE_PLUGIN,
    PackagedToolsError,
    packaged_skills,
    read_channel_tool,
    skill_file,
)
from legion.core._settings_models import (
    REMOVED_SECURITY_LEVEL,
    ChannelDescriptor,
    ChannelTool,
    Foundry,
    PersonalisationSettings,
    Placement,
    ProjectSettings,
    Provider,
    SettingsModel,
    ToolDescriptor,
    UnknownWorkerError,
    WorkerSystem,
    resolve_worker,
)
from legion.core._text import decode_text

OLD_CHANNEL_FIX = "Replace accounts in each channel row with its guardian in personalisation.json"
OLD_CHANNEL_ROWS = f"{OLD_CHANNEL_FIX}, then run legion status."


class Problem(TypedDict):
    problem: str
    fix: str


def finding(message: str, fix: str) -> Problem:
    return {"problem": message, "fix": fix}


DESCRIPTOR_PROBLEM = finding(
    "Legion could not load its tool or channel descriptors",
    "Replace this Legion installation with a clean copy from a trusted release and restart the session",
)


class _DuplicateKeyError(ValueError):
    pass


def problem_line(problem: Problem) -> str:
    return f"{problem['problem'].rstrip('.')}. Fix: {problem['fix'].rstrip('.')}."


def read_text(path: Path) -> str:
    return decode_text(path.read_bytes())[0]


# JSON allows a key twice and keeps the last value; legion settings reject it.
def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    data: dict[str, object] = {}
    for key, value in pairs:
        if key in data:
            raise _DuplicateKeyError
        data[key] = value
    return data


def _row_label(data: object, location: tuple[str | int, ...]) -> str:
    if len(location) < 2 or not isinstance(data, dict):
        return ""
    group, index = location[0], location[1]
    if not isinstance(group, str) or not isinstance(index, int):
        return ""
    kind = {"agents": "account", "workers": "worker", "channels": "channel"}.get(group)
    rows = data.get(group)
    if not kind or not isinstance(rows, list) or not 0 <= index < len(rows) or not isinstance(rows[index], dict):
        return ""
    identifier = rows[index].get("id")
    return f" ({kind} {identifier})" if isinstance(identifier, str) and re.fullmatch(NAME_PATTERN, identifier) else ""


def _invalid_json(file: str, location: str = "") -> Problem:
    return finding(f"{file}: invalid JSON{location}", f"Correct the JSON syntax in {file} and follow the bundled schema")


def _schema_problem(file: str, error: ErrorDetails, data: object) -> Problem:
    location = error["loc"]
    kind = error["type"]
    message = error["msg"]
    schema = f"the bundled {file.removesuffix('.json')}.schema.json"
    fix = f"Set this field to a value allowed by {schema}"
    if kind == "extra_forbidden":
        # The extra key can be a misplaced secret too.
        location = location[:-1]
        message = "unexpected setting"
        fix = f"Remove the key at this location that is absent from {schema}"
    elif kind == "removed_setting":
        if file == "project.json":
            message = "securityLevel is no longer supported"
            fix = REMOVED_SECURITY_LEVEL.rstrip(".")
        else:
            message = "guest is no longer supported"
            if error.get("ctx", {}).get("use_container"):
                fix = "Remove guest. For a supported default container, set worker to container, use a dedicated configDir and remove command and provider if present"
            else:
                fix = "Remove guest from this local account row"
    elif kind == "reserved_worker":
        index = error.get("ctx", {}).get("index")
        if isinstance(index, int):
            location = ("agents", index, "worker")
        message = "an SSH account uses an unqualified reserved worker alias"
        fix = "Prefix this account's worker alias with ssh:"
    elif location == ("schemaVersion",) and kind == "less_than_equal":
        message = "this file uses a newer settings format"
        fix = "Update Legion to a release that supports this settings format"
    elif kind == "missing":
        fix = f"Add this required field as defined in {schema}"
    elif kind == "json_invalid":
        return _invalid_json(file)
    elif not location:
        fix = f"Make this object conform to {schema}"
    where = "".join(f"[{part}]" if isinstance(part, int) else f".{part}" for part in location).removeprefix(".")
    where += _row_label(data, location)
    return finding(f"{file} {where}: {message}" if where else f"{file}: {message}", fix)


def read_channel(path: Path) -> ChannelDescriptor:
    channel = ChannelDescriptor.model_validate_json(path.read_text(encoding="utf-8"))
    for file in sorted((path.parent / "references/tools").glob("*.md")):
        ref = ChannelTool.model_validate_json(read_channel_tool(file))
        if ref.pairing and (channel.pairing_tool or not (ref.state or channel.state)):
            raise ValueError("pairing requires one tool with channel state")
        if ref.listener and channel.id != "telegram":
            raise ValueError("listener is only supported for Telegram")
        if ref.listener and not ref.receiver_pid_file:
            raise ValueError("a listener requires a receiver PID file")
        channel.tools[file.stem] = ref
    return channel


def load_descriptors[Descriptor: BaseModel](model: type[Descriptor], file_name: str) -> list[Descriptor]:
    if file_name == "tool.json":
        return [model.model_validate(load_tool_descriptor(tool_id)) for tool_id in packaged_skills(PLUGIN_ROOT)]
    paths = sorted((PLUGIN_ROOT / "skills").glob(f"legion-*/{file_name}"))
    return [model.model_validate(read_channel(path)) for path in paths]


SHARED_PLUGIN_FIELDS = ("command", "configEnv", "plugin", "install")


def resolve_tool_descriptor(source: Any, lookup: Callable[[str], Any]) -> ToolDescriptor:
    if isinstance(source, dict) and (provider_id := source.get("pluginFrom")) is not None:
        provider = lookup(provider_id) if isinstance(provider_id, str) else None
        if not isinstance(provider, dict) or provider.get("id") != provider_id or provider.get("pluginFrom"):
            raise ValueError("pluginFrom must name a provisioning tool directly")
        if any(field in source for field in SHARED_PLUGIN_FIELDS):
            raise ValueError("pluginFrom cannot override provisioning fields")
        source = source | {field: provider[field] for field in SHARED_PLUGIN_FIELDS if field in provider}
    return ToolDescriptor.model_validate(source)


def load_tool_descriptor(tool_id: str) -> ToolDescriptor | None:
    skills = packaged_skills(PLUGIN_ROOT)
    if tool_id not in skills:
        return None

    def read(name: str) -> Any:
        return json.loads(skill_file(skills[name], "tool.json").read_bytes()) if name in skills else None

    tool = resolve_tool_descriptor(read(tool_id), read)
    if tool.id != tool_id:
        raise PackagedToolsError(UPDATE_PLUGIN)
    return tool


def tool_title(tool_id: str) -> str:
    descriptor = load_tool_descriptor(tool_id)
    return descriptor.title if descriptor is not None else tool_id


def identity_controls(*, grants: bool = False, account_probe: bool = False) -> tuple[set[str], tuple[str, ...]]:
    names: set[str] = set()
    prefixes: list[str] = []
    for tool in load_descriptors(ToolDescriptor, "tool.json"):
        names.add(tool.config_env)
        if account_probe:
            prefixes.extend(getattr(load_limits(tool.id), "PROBE_IDENTITY_PREFIXES", ()))
        if policy := tool.identity_environment:
            names.update(policy.reserved, policy.clear_on_launch)
            if grants:
                names.update(policy.probe_defaults, policy.guest_defaults, (policy.config_variable,) if policy.config_variable else ())
                prefixes.extend(policy.grant_prefixes)
            if account_probe:
                prefixes.extend(policy.prefixes)
    return names, tuple(prefixes)


def placement_refusal(tool: ToolDescriptor, placement: Placement, system: WorkerSystem | None = None, *, show_system: bool = True) -> str | None:
    if tool.fixed_profile and placement != "local":
        return f"{tool.title} uses one local account. Add it without worker options."
    if placement == "container" and not tool.install.container:
        return f"{tool.title} does not run in a container"
    if placement == "ssh":
        if tool.id not in EXCHANGE_TOOLS:
            return f"{tool.title} does not run on SSH workers."
        systems = tool.install.ssh_systems
        if system not in systems and (system is not None or not systems):
            suffix = f" running {system}" if system is not None and show_system else ""
            return f"{tool.title} does not support SSH workers{suffix}; its skill lists: {', '.join(systems) or 'none'}."
    return None


def _first_use[Key](seen: dict[Key, int], key: Key, index: int) -> int | None:
    first = seen.setdefault(key, index)
    return first if first != index else None


def _account_problems(settings: PersonalisationSettings, tools: dict[str, ToolDescriptor] | None, home: Path | None) -> list[Problem]:
    problems: list[Problem] = []
    workers: dict[str, int] = {}
    for index, worker in enumerate(settings.workers or []):
        if (first := _first_use(workers, worker.id, index)) is not None:
            problems.append(
                finding(
                    f"Worker {worker.id} (workers[{index}]) duplicates worker {worker.id} (workers[{first}])",
                    "Remove the duplicate worker row or give it a unique ID",
                )
            )
    accounts: dict[str, int] = {}
    fixed_profiles: dict[str, int] = {}
    for index, agent in enumerate(settings.agents):
        label = f"Account {agent.id} (agents[{index}])"
        if (first := _first_use(accounts, agent.id, index)) is not None:
            problems.append(finding(f"{label} duplicates account {agent.id} (agents[{first}])", "Remove the duplicate account row or give it a unique ID"))
        tool = tools.get(agent.tool) if tools is not None else None
        if tools is not None and tool is None:
            problems.append(finding(f"{label} uses an unknown tool", f"Set tool to one of: {', '.join(sorted(tools))}"))
        if tool and tool.fixed_profile:
            if (first := _first_use(fixed_profiles, tool.id, index)) is not None:
                problems.append(finding(f"{label} duplicates the fixed account in agents[{first}]", "Keep one account for this tool and switch login in the tool"))
            profile_home = home or Path.home()
            if not is_default_home(profile_home):
                problems.append(finding(f"{label} requires Legion's default home", "Remove this account from these settings and add it in Legion's default home"))
            elif agent.config_dir and (stock := tool.plugin.default_config_dir):
                profile = resolve_directory(home_path(agent.config_dir, profile_home))
                if agent.command or agent.provider or not same_path(profile, resolve_directory(home_path(stock, profile_home))):
                    problems.append(finding(f"{label} must use its default profile", f"Set configDir to {stock} and remove command and provider"))
        try:
            worker = resolve_worker(settings, agent.worker)
        except UnknownWorkerError:
            problems.append(
                finding(
                    f"{label} uses an unknown worker",
                    "Set worker to a registered SSH worker that supports this tool, or set worker to local and give the account a local configDir",
                )
            )
            continue
        if tool is not None and (reason := placement_refusal(tool, worker.kind, worker.system, show_system=False)):
            target = f"worker {worker.alias} (workers[{workers[worker.alias]}])" if worker.alias is not None else "its configured placement"
            problems.append(
                finding(
                    f"{label} cannot use {target}. {reason}",
                    "Set worker to local and give the account a local configDir, or select a worker supported by this tool",
                )
            )
    return problems


def _channel_problems(settings: PersonalisationSettings, channel_kinds: list[ChannelDescriptor] | None) -> list[Problem]:
    problems: list[Problem] = []
    ids: dict[str, int] = {}
    owners: dict[tuple[str, str], int] = {}
    kinds = {kind.id for kind in channel_kinds or []}
    for index, channel in enumerate(settings.channels):
        label = f"Channel {channel.id} (channels[{index}])"
        if (first := _first_use(ids, channel.id, index)) is not None:
            problems.append(finding(f"{label} duplicates channel {channel.id} (channels[{first}])", "Remove the duplicate channel row or give it a unique ID"))
        if channel_kinds is not None and channel.kind not in kinds:
            problems.append(
                finding(
                    f"{label} uses an unknown channel kind",
                    "Set kind to a supported channel kind and use a verified target for that kind, or remove this channel row",
                )
            )
        first = _first_use(owners, (channel.guardian, channel.kind), index)
        if first is not None and (other := settings.channels[first]).id != channel.id:
            problems.append(
                finding(
                    f"{label} conflicts with channel {other.id} (channels[{first}]). Guardian {channel.guardian} already owns a channel of this kind",
                    "Choose a Guardian with a usable profile who has no channel of this kind, or remove this channel row",
                )
            )
    return problems


def _deployment_problems(prefix: str, provider: Provider, foundry: Foundry | None) -> list[Problem]:
    problems: list[Problem] = []
    names: dict[str, int] = {}
    aliases: dict[str, int] = {}
    for index, deployment in enumerate(provider.deployments):
        row = f"{prefix}.deployments[{index}]"
        if (first := _first_use(names, deployment.name, index)) is not None:
            problems.append(finding(f"{row}.name: duplicate deployment name also used at deployments[{first}]", "Remove the duplicate deployment or give it a unique name"))
        if (alias := deployment.alias) is None:
            continue
        if (first := _first_use(aliases, alias, index)) is not None:
            problems.append(
                finding(
                    f"{row}.alias: duplicate deployment alias also used at deployments[{first}]",
                    "Remove alias from this deployment or give it an unused alias supported by the tool",
                )
            )
        if foundry is not None and alias not in foundry.aliases:
            problems.append(finding(f"{row}.alias: the tool does not support this alias", "Remove alias from this deployment or select an alias supported by the tool"))
    if provider.default not in names:
        problems.append(finding(f"{prefix}.default: does not match a deployment", "Set default to the name of an existing deployment in this account"))
    return problems


def _provider_problems(settings: PersonalisationSettings, tools: dict[str, ToolDescriptor] | None) -> list[Problem]:
    problems: list[Problem] = []
    for index, agent in enumerate(settings.agents):
        provider = agent.provider
        if provider is None:
            continue
        label = f"Account {agent.id} (agents[{index}])"
        if agent.command is not None:
            problems.append(finding(f"{label} defines a custom command for a provider account", "Remove command from this account"))
        prefix = f"{label} provider"
        if provider.kind != "foundry":
            problems.append(
                finding(
                    f"{prefix}.kind: unsupported provider",
                    "Set kind to foundry for a Foundry endpoint, or remove provider to use a subscription account",
                )
            )
            continue
        tool = tools.get(agent.tool) if tools is not None else None
        if tool is not None and tool.foundry is None:
            problems.append(
                finding(
                    f"{prefix}: the tool does not support Foundry",
                    "Select a tool that supports Foundry for this account, or remove provider to use a subscription account",
                )
            )
        problems.extend(_deployment_problems(prefix, provider, tool.foundry if tool is not None else None))
    return problems


def validation_descriptors() -> tuple[list[ToolDescriptor] | None, list[ChannelDescriptor] | None]:
    tools = None
    channels = None
    with suppress(OSError, ValueError):
        tools = load_descriptors(ToolDescriptor, "tool.json")
    with suppress(OSError, ValueError):
        channels = load_descriptors(ChannelDescriptor, "channel.json")
    return tools, channels


def settings_reference_problems(settings: PersonalisationSettings, tools: list[ToolDescriptor] | None, channels: list[ChannelDescriptor] | None, *, home: Path | None = None) -> list[Problem]:
    descriptors = {tool.id: tool for tool in tools} if tools is not None else None
    return _account_problems(settings, descriptors, home) + _channel_problems(settings, channels) + _provider_problems(settings, descriptors)


def _semantic_problems(settings: PersonalisationSettings, home: Path | None) -> list[Problem]:
    tools, channels = validation_descriptors()
    if tools is None or channels is None:
        return [DESCRIPTOR_PROBLEM]
    return settings_reference_problems(settings, tools, channels, home=home)


# Shape problems stop the reference and provider checks, which need a well-formed file.
def check_text[Settings: SettingsModel](model: type[Settings], text: str, *, references: bool = True, home: Path | None = None) -> tuple[Settings | None, list[Problem]]:
    file = "personalisation.json" if model is PersonalisationSettings else "project.json"
    try:
        data = json.loads(text, object_pairs_hook=_unique_keys)
    except json.JSONDecodeError as error:
        return None, [_invalid_json(file, f" at line {error.lineno}, column {error.colno}")]
    except _DuplicateKeyError:
        return None, [finding(f"{file}: duplicate key in a JSON object", "Keep just one entry for each key within its object")]
    except (RecursionError, ValueError):
        return None, [_invalid_json(file)]
    try:
        settings = model.model_validate_json(text)
    except ValidationError as error:
        rows = data.get("channels") if model is PersonalisationSettings and isinstance(data, dict) else None
        old_rows = {index for index, row in enumerate(rows) if isinstance(row, dict) and "accounts" in row} if isinstance(rows, list) else set()
        problems: list[Problem] = []
        if old_rows:
            locations = ", ".join(f"channels[{index}]" + _row_label(data, ("channels", index)) for index in sorted(old_rows))
            problems.append(finding(f"personalisation.json: channel rows still use accounts at {locations}", OLD_CHANNEL_FIX))
        for issue in error.errors(include_input=False):
            location = issue["loc"]
            old_row_error = len(location) == 3 and location[0] == "channels" and location[1] in old_rows
            if old_row_error and (location[2] == "accounts" or (location[2] == "guardian" and issue["type"] == "missing")):
                continue
            problems.append(_schema_problem(file, issue, data))
        return None, problems
    problems = []
    if references and isinstance(settings, PersonalisationSettings):
        for problem in _semantic_problems(settings, home):
            problems.append(problem if problem == DESCRIPTOR_PROBLEM else {**problem, "problem": f"{file}: {problem['problem']}"})
    return settings, problems


def settings_issues(settings: PersonalisationSettings, *, home: Path | None = None) -> list[str]:
    data = settings.model_dump(by_alias=True, exclude_none=True)
    try:
        settings = PersonalisationSettings.model_validate(data)
    except ValidationError as error:
        problems = [_schema_problem("personalisation.json", issue, data) for issue in error.errors(include_input=False)]
        return [problem["problem"].removeprefix("personalisation.json ").removeprefix("personalisation.json: ") + "." for problem in problems]
    return [f"{problem['problem'].rstrip('.')}." for problem in _semantic_problems(settings, home)]


def project_problems(path: Path) -> list[Problem]:
    try:
        text = read_text(path)
    except OSError:
        return [finding("project.json cannot be read", "Put a readable JSON file at .legion/configuration/project.json. Move any directory at that path aside first")]
    except UnicodeError:
        return [finding("project.json has an unreadable text encoding", "Open .legion/configuration/project.json with its original encoding and save it as UTF-8")]
    return check_text(ProjectSettings, text)[1]


def project_issues(path: Path) -> list[str]:
    return [problem_line(problem) for problem in project_problems(path)]
