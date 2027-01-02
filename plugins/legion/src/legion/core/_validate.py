import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

from pydantic import (
    ValidationError,
)
from pydantic_core import ErrorDetails

from legion.core import _files
from legion.core._skill_limits import load_limits
from legion.core._exchange_tools import EXCHANGE_TOOLS
from legion.core._plugin import (
    NAME_PATTERN,
    PLUGIN_ROOT,
    UPDATE_PLUGIN,
    PackagedToolsError,
    packaged_skills,
    skill_file,
)
from legion.core._settings_models import (
    Agent,
    Foundry,
    PersonalisationSettings,
    Placement,
    ProjectSettings,
    Provider,
    ResolvedWorker,
    SettingsModel,
    ToolDescriptor,
    UnknownWorkerError,
    WorkerSystem,
    resolve_worker,
)
from legion.core._text import decode_text


class Problem(TypedDict):
    problem: str
    fix: str


def finding(message: str, fix: str) -> Problem:
    return {"problem": message, "fix": fix}


DESCRIPTOR_PROBLEM = finding(
    "Legion could not load its tool descriptors",
    "Replace this Legion installation with a clean copy from a trusted release and restart the session",
)
RETIRED_SETTINGS = {
    "guardian_story": "The Guardian story is now always on. Legion removed the old option and kept a copy.",
    "channels": "Legion removed the old channel settings and kept a copy. To connect Telegram again, open Channels.",
}
UPDATE_SETTINGS = "Update Legion to a release that supports this settings format"


class DuplicateKeyError(ValueError):
    pass


@dataclass(frozen=True)
class PersonalisationDocument:
    original: bytes
    data: object
    retired: dict[str, object]


def problem_line(problem: Problem) -> str:
    separator = "\n" if "\n" in problem["fix"] else " Fix: "
    return f"{problem['problem'].rstrip('.')}.{separator}{problem['fix'].rstrip('.')}."


def newer_settings(problems: list[Problem]) -> bool:
    return any(problem["fix"] == UPDATE_SETTINGS for problem in problems)


def read_text(path: Path) -> str:
    return decode_text(_files.read_bytes(path))[0]


# JSON allows a key twice and keeps the last value; legion settings reject it.
def _unique_json_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    data: dict[str, object] = {}
    for key, value in pairs:
        if key in data:
            raise DuplicateKeyError
        data[key] = value
    return data


def personalisation_data(source: str | bytes) -> PersonalisationDocument:
    original = source.encode("utf-8") if isinstance(source, str) else source
    text = source if isinstance(source, str) else decode_text(source)[0]
    data = json.loads(text, object_pairs_hook=_unique_json_keys)
    # All retired paths currently name root settings.
    retired = {path: data.pop(path) for path in RETIRED_SETTINGS if path in data} if isinstance(data, dict) else {}
    return PersonalisationDocument(original, data, retired)


def has_retired_settings(text: str) -> bool:
    try:
        return bool(personalisation_data(text).retired)
    except (ValueError, RecursionError):
        return False


def _row_label(data: object, location: tuple[str | int, ...]) -> str:
    if len(location) < 2 or not isinstance(data, dict):
        return ""
    group, index = location[0], location[1]
    if not isinstance(group, str) or not isinstance(index, int):
        return ""
    kind = {"agents": "account", "workers": "worker"}.get(group)
    rows = data.get(group)
    if not kind or not isinstance(rows, list) or not 0 <= index < len(rows) or not isinstance(rows[index], dict):
        return ""
    identifier = rows[index].get("id")
    return f" ({kind} {identifier})" if isinstance(identifier, str) and re.fullmatch(NAME_PATTERN, identifier) else ""


def _invalid_json(file: str, location: str = "") -> Problem:
    return finding(f"{file}: invalid JSON{location}", f"Correct the JSON syntax in {file} and follow the bundled schema")


def unknown_name(key: str | int) -> str | None:
    return key if isinstance(key, str) and re.fullmatch(r"[a-zA-Z_]{1,32}", key) else None


def _schema_problem(file: str, error: ErrorDetails, data: object, *, name_unknown: bool = False) -> Problem:
    location = error["loc"]
    kind = error["type"]
    message = error["msg"]
    schema = f"the bundled {file.removesuffix('.json')}.schema.json"
    fix = f"Set this field to a value allowed by {schema}"
    if kind == "extra_forbidden":
        # Only show setting-shaped names, and only in the plan that removes them.
        key = location[-1]
        if not (name_unknown and unknown_name(key)):
            location = location[:-1]
            message = "a setting that Legion does not know" if name_unknown else "unexpected setting"
        else:
            message = "unexpected setting"
        fix = f"Remove the key at this location that is absent from {schema}"
    elif kind == "reserved_worker":
        index = error.get("ctx", {}).get("index")
        if isinstance(index, int):
            location = ("agents", index, "worker")
        message = "an SSH account uses an unqualified reserved worker alias"
        fix = "Prefix this account's worker alias with ssh:"
    elif location == ("schemaVersion",) and kind == "less_than_equal":
        message = "this file uses a newer settings format"
        fix = UPDATE_SETTINGS
    elif kind == "missing":
        fix = f"Add this required field as defined in {schema}"
    elif kind == "json_invalid":
        return _invalid_json(file)
    elif not location:
        fix = f"Make this object conform to {schema}"
    where = "".join(f"[{part}]" if isinstance(part, int) else f".{part}" for part in location).removeprefix(".")
    where += _row_label(data, location)
    return finding(f"{file} {where}: {message}" if where else f"{file}: {message}", fix)


def load_descriptors() -> list[ToolDescriptor]:
    tools = []
    for tool_id in packaged_skills(PLUGIN_ROOT):
        tool = load_tool_descriptor(tool_id)
        if tool is None:
            raise PackagedToolsError(UPDATE_PLUGIN)
        tools.append(tool)
    return tools


def load_tool_descriptor(tool_id: str) -> ToolDescriptor | None:
    folder = packaged_skills(PLUGIN_ROOT).get(tool_id)
    if folder is None:
        return None
    tool = ToolDescriptor.model_validate_json(skill_file(folder, "tool.json").read_bytes())  # file-ok: Legion's own package
    if tool.id != tool_id:
        raise PackagedToolsError(UPDATE_PLUGIN)
    return tool


def tool_title(tool_id: str) -> str:
    descriptor = load_tool_descriptor(tool_id)
    return descriptor.title if descriptor is not None else tool_id


def identity_controls(*, grants: bool = False, account_probe: bool = False) -> tuple[set[str], tuple[str, ...]]:
    names: set[str] = set()
    prefixes: list[str] = []
    for tool in load_descriptors():
        if tool.config_env:
            names.add(tool.config_env)
        if account_probe:
            prefixes.extend(getattr(load_limits(tool.id), "PROBE_IDENTITY_PREFIXES", ()))
        if policy := tool.identity_environment:
            names.update(policy.reserved, policy.clear_on_launch)
            if grants:
                names.update(policy.defaults, policy.probe_defaults, policy.guest_defaults, (policy.config_variable,) if policy.config_variable else ())
                prefixes.extend(policy.grant_prefixes)
            if account_probe:
                prefixes.extend(policy.prefixes)
    return names, tuple(prefixes)


def placement_refusal(tool: ToolDescriptor, placement: Placement, system: WorkerSystem | None = None, *, show_system: bool = True) -> str | None:
    capabilities = tool.member.capabilities if tool.member else []
    if placement == "container" and "container" not in capabilities:
        return f"{tool.title} does not run in a container"
    if placement == "ssh":
        if tool.id not in EXCHANGE_TOOLS:
            return f"{tool.title} does not run on SSH workers."
        systems = [capability.removeprefix("ssh-") for capability in capabilities if capability.startswith("ssh-")]
        if system not in systems and (system is not None or not systems):
            suffix = f" running {system}" if system is not None and show_system else ""
            return f"{tool.title} does not support SSH workers{suffix}; its skill lists: {', '.join(systems) or 'none'}."
    return None


def _first_use[Key](seen: dict[Key, int], key: Key, index: int) -> int | None:
    first = seen.setdefault(key, index)
    return first if first != index else None


def _signin_place(tool: ToolDescriptor | None, worker: ResolvedWorker) -> str | None:
    if tool and tool.shared_signin and worker.kind != "container":
        return worker.identity if worker.kind == "ssh" else "local"
    return None


def shared_signin_account(settings: PersonalisationSettings, tool: ToolDescriptor, worker: ResolvedWorker, *, excluding: str | None = None) -> Agent | None:
    place = _signin_place(tool, worker)
    if place is not None:
        for agent in settings.agents:
            if agent.tool == tool.id and agent.provider is None and agent.id != excluding and _signin_place(tool, resolve_worker(settings, agent.worker)) == place:
                return agent
    return None


@dataclass(frozen=True)
class SharedSigninAccounts:
    tool: str
    place: str
    accounts: list[str]


def _shared_signin_problem(tool: str, place: str, accounts: list[str], legion: str) -> Problem:
    count = {2: "two", 3: "three"}.get(len(accounts), str(len(accounts)))
    choices = ["Only one can work here. Choose the one to keep.", "What you can do:"]
    for keep in accounts:
        choices.append(f"  Keep {keep}")
        choices.extend(f"    {legion} account remove {other}" for other in accounts if other != keep)
    choices.append("Removing a registration leaves its files and your sign-in in place.")
    return finding(
        f"Legion cannot start: your settings have {count} {tool} accounts for {place}, {', '.join(accounts[:-1])} and {accounts[-1]}.",
        "\n".join(choices),
    )


def _account_problems(settings: PersonalisationSettings, tools: dict[str, ToolDescriptor] | None, legion: str) -> list[Problem]:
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
    shared: dict[str, dict[str, SharedSigninAccounts]] = {}
    for index, agent in enumerate(settings.agents):
        label = f"Account {agent.id} (agents[{index}])"
        if (first := _first_use(accounts, agent.id, index)) is not None:
            problems.append(finding(f"{label} duplicates account {agent.id} (agents[{first}])", "Remove the duplicate account row or give it a unique ID"))
        tool = tools.get(agent.tool) if tools is not None else None
        if tools is not None and tool is None:
            problems.append(finding(f"{label} uses an unknown tool", f"Set tool to one of: {', '.join(sorted(tools))}"))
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
        if tool is not None and agent.provider is None and (place := _signin_place(tool, worker)) is not None:
            place_label = f"SSH worker {worker.alias}" if worker.alias else "this computer"
            group = shared.setdefault(tool.id, {}).setdefault(place, SharedSigninAccounts(tool.title, place_label, []))
            if agent.id not in group.accounts:
                group.accounts.append(agent.id)
        if tool is not None and (reason := placement_refusal(tool, worker.kind, worker.system, show_system=False)):
            target = f"worker {worker.alias} (workers[{workers[worker.alias]}])" if worker.alias is not None else "its configured placement"
            problems.append(
                finding(
                    f"{label} cannot use {target}. {reason}",
                    "Set worker to local and give the account a local configDir, or select a worker supported by this tool",
                )
            )
    problems.extend(_shared_signin_problem(group.tool, group.place, group.accounts, legion) for places in shared.values() for group in places.values() if len(group.accounts) > 1)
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


def validation_descriptors() -> list[ToolDescriptor] | None:
    try:
        return load_descriptors()
    except (OSError, ValueError):
        return None


def settings_reference_problems(settings: PersonalisationSettings, tools: list[ToolDescriptor] | None, *, legion: str = "legion") -> list[Problem]:
    descriptors = {tool.id: tool for tool in tools} if tools is not None else None
    return _account_problems(settings, descriptors, legion) + _provider_problems(settings, descriptors)


def _semantic_problems(settings: PersonalisationSettings, legion: str = "legion") -> list[Problem]:
    tools = validation_descriptors()
    if tools is None:
        return [DESCRIPTOR_PROBLEM]
    return settings_reference_problems(settings, tools, legion=legion)


def check_text[Settings: SettingsModel](
    model: type[Settings], text: str, *, references: bool = True, name_unknown: bool = False, unknown: list[list[str | int]] | None = None, legion: str = "legion"
) -> tuple[Settings | None, list[Problem]]:
    file = "personalisation.json" if model is PersonalisationSettings else "project.json"
    try:
        if file == "personalisation.json":
            document = personalisation_data(text)
            data = document.data
            if document.retired:
                text = json.dumps(data)
        else:
            data = json.loads(text, object_pairs_hook=_unique_json_keys)
    except json.JSONDecodeError as error:
        return None, [_invalid_json(file, f" at line {error.lineno}, column {error.colno}")]
    except DuplicateKeyError:
        return None, [finding(f"{file}: duplicate key in a JSON object", "Keep just one entry for each key within its object")]
    except (RecursionError, ValueError):
        return None, [_invalid_json(file)]
    try:
        settings = model.model_validate_json(text)
    except ValidationError as error:
        issues = error.errors(include_input=False)
        if unknown is not None and all(issue["type"] == "extra_forbidden" for issue in issues):
            unknown.extend(list(issue["loc"]) for issue in issues)
        return None, [_schema_problem(file, issue, data, name_unknown=name_unknown) for issue in issues]
    problems = []
    if references and isinstance(settings, PersonalisationSettings):
        for problem in _semantic_problems(settings, legion):
            problems.append(problem if problem == DESCRIPTOR_PROBLEM else {**problem, "problem": f"{file}: {problem['problem']}"})
    return settings, problems


def settings_issues(settings: PersonalisationSettings, *, references: bool = True) -> list[str]:
    data = settings.model_dump(by_alias=True, exclude_none=True)
    try:
        settings = PersonalisationSettings.model_validate(data)
    except ValidationError as error:
        problems = [_schema_problem("personalisation.json", issue, data) for issue in error.errors(include_input=False)]
        return [problem["problem"].removeprefix("personalisation.json ").removeprefix("personalisation.json: ") + "." for problem in problems]
    return [f"{problem['problem'].rstrip('.')}." for problem in _semantic_problems(settings)] if references else []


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
