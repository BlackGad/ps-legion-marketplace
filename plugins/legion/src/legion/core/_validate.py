import json
from pathlib import Path
from typing import TypedDict

from pydantic import (
    BaseModel,
    ValidationError,
)
from pydantic_core import ErrorDetails

from legion.core._exchange_archive import EXCHANGE_TOOLS
from legion.core._plugin import (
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
    PersonalisationSettings,
    Placement,
    ProjectSettings,
    SettingsModel,
    ToolDescriptor,
    UnknownWorkerError,
    WorkerSystem,
    resolve_worker,
)
from legion.core._skill_limits import load_limits, tool_label
from legion.core._text import decode_text

OLD_CHANNEL_FIX = "Replace accounts in each channel row with its guardian in personalisation.json"
OLD_CHANNEL_ROWS = f"{OLD_CHANNEL_FIX}, then run legion status."
GUEST_FIX = (
    "Remove guest from local account records in personalisation.json. "
    "For a former container account, remove its record, keep its folder, and re-add it with legion account add <tool> <id> --container default"
)
INSTALL_FIX = "run legion install"


class Problem(TypedDict):
    problem: str
    fix: str


def problem_line(problem: Problem) -> str:
    return f"{problem['problem'].rstrip('.')}. Fix: {problem['fix'].rstrip('.')}."


def read_text(path: Path) -> str:
    return decode_text(path.read_bytes())[0]


# JSON allows a key twice and keeps the last value; legion settings reject it.
def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    data: dict[str, object] = {}
    for key, value in pairs:
        if key in data:
            raise ValueError("duplicate key")
        data[key] = value
    return data


def _schema_problem(file: str, error: ErrorDetails) -> Problem:
    location = error["loc"]
    kind = error["type"]
    message = error["msg"]
    fix = f"Correct this field in {file}"
    if kind == "extra_forbidden":
        # The extra key can be a misplaced secret too.
        location = location[:-1]
        message = "unexpected setting"
        fix = f"Remove the unsupported field from {file}"
    elif kind == "removed_setting":
        if file == "project.json":
            message = "securityLevel is no longer supported"
            fix = REMOVED_SECURITY_LEVEL.rstrip(".")
        else:
            message = "guest is no longer supported"
            fix = GUEST_FIX
    elif kind == "reserved_worker":
        message = "an SSH account uses an unqualified reserved worker alias"
        fix = "Prefix the account's worker alias with ssh: in personalisation.json"
    elif not location:
        fix = f"Correct the settings in {file}"
    where = "".join(f"[{part}]" if isinstance(part, int) else f".{part}" for part in location).removeprefix(".")
    return {"problem": f"{file} {where}: {message}" if where else f"{file}: {message}", "fix": fix}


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


def load_tool_descriptor(tool_id: str) -> ToolDescriptor | None:
    folder = packaged_skills(PLUGIN_ROOT).get(tool_id)
    if folder is None:
        return None
    tool = ToolDescriptor.model_validate_json(skill_file(folder, "tool.json").read_bytes())
    if tool.id != tool_id:
        raise PackagedToolsError(UPDATE_PLUGIN)
    return tool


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


def placement_refusal(tool: ToolDescriptor, placement: Placement, system: WorkerSystem | None = None) -> str | None:
    if placement == "container" and not tool.install.container:
        return f"{tool_label(tool.id, full=True)} does not run in a container"
    if placement == "ssh":
        if tool.id not in EXCHANGE_TOOLS:
            return f"{tool_label(tool.id, full=True)} does not run on SSH workers."
        systems = tool.install.ssh_systems
        if system not in systems and (system is not None or not systems):
            suffix = f" running {system}" if system is not None else ""
            return f"{tool_label(tool.id, full=True)} does not support SSH workers{suffix}; its skill lists: {', '.join(systems) or 'none'}."
    return None


def _settings_problem(description: str, fix: str) -> Problem:
    return {"problem": f"personalisation.json {description}", "fix": fix}


def _reference_problems(settings: PersonalisationSettings, tools: list[ToolDescriptor], channel_kinds: list[ChannelDescriptor]) -> list[Problem]:
    problems: list[Problem] = []
    descriptors = {tool.id: tool for tool in tools}
    worker_ids: set[str] = set()
    for index, worker in enumerate(settings.workers or []):
        if worker.id in worker_ids:
            problems.append(_settings_problem(f"workers[{index}].id: duplicate worker ID", "Give each worker a unique ID"))
        worker_ids.add(worker.id)
    ids: set[str] = set()
    for index, agent in enumerate(settings.agents):
        row = f"agents[{index}]"
        if agent.id in ids:
            problems.append(_settings_problem(f"{row}.id: duplicate account ID", "Give each account a unique ID"))
        tool = descriptors.get(agent.tool)
        if tool is None:
            problems.append(_settings_problem(f"{row}.tool: unknown tool", "Choose a supported tool"))
        try:
            worker = resolve_worker(settings, agent.worker)
        except UnknownWorkerError:
            problems.append(_settings_problem(f"{row}.worker: unknown worker", "Choose a registered worker"))
        else:
            if tool is not None and (reason := placement_refusal(tool, worker.kind, worker.system)):
                problems.append(_settings_problem(f"{row}.worker: {reason}", "Choose a worker supported by the tool"))
        ids.add(agent.id)
    channel_ids: set[str] = set()
    owners: dict[tuple[str, str], int] = {}
    kinds = {kind.id for kind in channel_kinds}
    for index, channel in enumerate(settings.channels):
        row = f"channels[{index}]"
        if channel.id in channel_ids:
            problems.append(_settings_problem(f"{row}.id: duplicate channel ID", "Give each channel a unique ID"))
        channel_ids.add(channel.id)
        if channel.kind not in kinds:
            problems.append(_settings_problem(f"{row}.kind: unknown channel kind", "Choose a supported channel kind"))
        first = owners.setdefault((channel.guardian, channel.kind), index)
        if settings.channels[first].id != channel.id:
            problems.append(_settings_problem(f"{row}.guardian: already owns a channel of this kind at channels[{first}]", "Choose a different Guardian for this channel"))
    return problems


def _provider_problems(settings: PersonalisationSettings, tools: list[ToolDescriptor]) -> list[Problem]:
    problems: list[Problem] = []
    for index, agent in enumerate(settings.agents):
        provider = agent.provider
        if provider is None:
            continue
        if agent.command is not None:
            problems.append(_settings_problem(f"agents[{index}].command: only subscription accounts allow a custom command", "Remove command from this account"))
        prefix = f"agents[{index}].provider"
        if provider.kind != "foundry":
            problems.append(_settings_problem(f"{prefix}.kind: unsupported provider", "Set kind to foundry"))
            continue
        matching = [tool for tool in tools if tool.id == agent.tool]
        if not matching:
            problems.append(_settings_problem(f"{prefix}: the account uses an unknown tool", "Choose a tool that supports Foundry"))
            continue
        foundry = matching[0].foundry
        if foundry is None:
            problems.append(_settings_problem(f"{prefix}: the tool does not support Foundry", "Choose a tool that supports Foundry"))
            continue
        names: set[str] = set()
        aliases: set[str] = set()
        for deployment_index, deployment in enumerate(provider.deployments):
            row = f"{prefix}.deployments[{deployment_index}]"
            if deployment.name in names:
                problems.append(_settings_problem(f"{row}.name: duplicate deployment name", "Give each deployment a unique name"))
            names.add(deployment.name)
            alias = deployment.alias
            if alias:
                if alias in aliases:
                    problems.append(_settings_problem(f"{row}.alias: duplicate deployment alias", "Give each deployment a unique alias"))
                aliases.add(alias)
                if alias not in foundry.aliases:
                    problems.append(_settings_problem(f"{row}.alias: the tool does not support this alias", "Choose an alias supported by the tool"))
        if provider.default not in names:
            problems.append(_settings_problem(f"{prefix}.default: does not match a deployment", "Set default to a deployment name"))
    return problems


def _semantic_problems(settings: PersonalisationSettings) -> list[Problem]:
    try:
        tools = load_descriptors(ToolDescriptor, "tool.json")
        channels = load_descriptors(ChannelDescriptor, "channel.json")
    except (OSError, ValueError):
        return [{"problem": "Legion could not load its tool or channel descriptors", "fix": "Run legion update"}]
    return _reference_problems(settings, tools, channels) + _provider_problems(settings, tools)


# Shape problems stop the reference and provider checks, which need a well-formed file.
def check_text[Settings: SettingsModel](model: type[Settings], text: str, *, references: bool = True) -> tuple[Settings | None, list[Problem]]:
    file = "personalisation.json" if model is PersonalisationSettings else "project.json"
    try:
        data = json.loads(text, object_pairs_hook=_unique_keys)
    except json.JSONDecodeError as error:
        return None, [{"problem": f"{file}: invalid JSON at line {error.lineno}, column {error.colno}", "fix": f"Correct the JSON syntax in {file}"}]
    except (ValueError, RecursionError):
        return None, [{"problem": f"{file}: cannot parse JSON with unique keys", "fix": f"Check the JSON structure and remove duplicate keys from {file}"}]
    try:
        settings = model.model_validate_json(text)
    except ValidationError as error:
        rows = data.get("channels") if model is PersonalisationSettings and isinstance(data, dict) else None
        old_rows = {index for index, row in enumerate(rows) if isinstance(row, dict) and "accounts" in row} if isinstance(rows, list) else set()
        problems: list[Problem] = [{"problem": "personalisation.json: channel rows still use accounts", "fix": OLD_CHANNEL_FIX}] if old_rows else []
        for issue in error.errors(include_input=False):
            location = issue["loc"]
            old_row_error = len(location) == 3 and location[0] == "channels" and location[1] in old_rows
            if old_row_error and (location[2] == "accounts" or (location[2] == "guardian" and issue["type"] == "missing")):
                continue
            problems.append(_schema_problem(file, issue))
        return None, problems
    problems = _semantic_problems(settings) if references and isinstance(settings, PersonalisationSettings) else []
    return settings, problems


def validate_text(kind: str, text: str, *, references: bool = True) -> list[str]:
    model = PersonalisationSettings if kind == "personalisation" else ProjectSettings
    _, problems = check_text(model, text, references=references)
    return [OLD_CHANNEL_ROWS if problem["fix"] == OLD_CHANNEL_FIX else problem_line(problem) for problem in problems]


def settings_issues(settings: PersonalisationSettings) -> list[str]:
    try:
        settings = PersonalisationSettings.model_validate(settings.model_dump(by_alias=True, exclude_none=True))
    except ValidationError as error:
        return [problem_line(_schema_problem("personalisation.json", issue)) for issue in error.errors(include_input=False)]
    return [problem_line(problem) for problem in _semantic_problems(settings)]


def project_problems(path: Path) -> list[Problem]:
    try:
        text = read_text(path)
    except (OSError, ValueError):
        return [{"problem": "project.json cannot be read", "fix": "Make .legion/configuration/project.json a readable JSON file"}]
    return check_text(ProjectSettings, text)[1]


def project_issues(path: Path) -> list[str]:
    return [problem_line(problem) for problem in project_problems(path)]
