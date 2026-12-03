# Plan and apply changes to Legion installations and accounts.

import json
import os
import re
import sys
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from functools import cache, cmp_to_key, partial
from pathlib import Path
from typing import Literal

import click
from filelock import FileLock

from legion.core._apply import (
    Plan,
    Say,
    Step,
    StepResult,
    apply,
)
from legion.core import _generated, _settings_io, _stop_event
from legion.core._home import (
    create_guardian,
    full_path,
    guardian_profile,
    is_reparse,
    owner_path_safe,
    path_contains,
    run_folder,
    same_path,
    scan_guardians,
    settings_path,
)
from legion.core._plugin import DEFAULT_SOURCE, PLUGIN_ROOT
from legion.core._settings_models import (
    Agent,
    CatalogTool,
    PersonalisationSettings,
    PluginPin,
    ToolDescriptor,
    ToolsCatalog,
)
from legion.core._validate import read_text
from legion.services.accounts import _accounts, _launchers
from legion.services.installation import (
    _knowledge_hub,
    _tool_install,
    _user_path,
    _uv_tool,
)
from legion.services.installation._update import compare_versions
from legion.services.lifecycle import _plugins, _targets
from legion.services.lifecycle._catalog import (
    CatalogError,
    catalog_tool,
    load_catalog,
    stable_version,
)
from legion.services.repository._footprints import FootprintError

Intent = Literal["setup", "install", "update"]
Copy = tuple[str, Path]
NOTES_TEMPLATE = PLUGIN_ROOT / "skills/legion-personalisation/references/notes-template.md"
DEFAULT_GUARDIAN = "guardian"
NEEDS_SETUP = "Some steps need approval. Run legion setup."
GUARDIAN_DONE = "skip: first guardian (already done)"


class LifecycleError(ValueError):
    pass


ERRORS = (
    LifecycleError,
    CatalogError,
    _plugins.PluginError,
    _settings_io.SettingsError,
    _accounts.AccountError,
    _launchers.LauncherError,
    _tool_install.ToolInstallError,
    _uv_tool.UvToolError,
    _knowledge_hub.KnowledgeError,
    FootprintError,
    OSError,
)


@contextmanager
def saved_path() -> Iterator[None]:
    before = os.environ.get("PATH")
    try:
        _add_saved_folders()
        yield
    finally:
        if before is None:
            os.environ.pop("PATH", None)
        else:
            os.environ["PATH"] = before


def _add_saved_folders() -> None:
    if sys.platform == "win32":
        path = os.environ.get("PATH", "")
        for folder in _user_path.persistent_folders():
            if not path_contains(path, Path(folder)):
                path = os.pathsep.join(filter(None, (path, folder)))
        os.environ["PATH"] = path


def plan(
    home: Path,
    intent: Intent,
    *,
    source: str | Path = DEFAULT_SOURCE,
    source_explicit: bool = False,
    ref: str = "release",
    dry_run: bool = False,
    account_tool: str | None = None,
    account_id: str | None = None,
    knowledge: bool | None = None,
    guardian: str = DEFAULT_GUARDIAN,
    self_update: bool = False,
    finishing: bool = False,
) -> Plan:
    home = full_path(home)
    if intent == "update" and not dry_run and sys.platform == "win32" and _stop_event.has_registered_ancestor(home):
        raise LifecycleError("Close this Legion session, run `legion update` from a terminal, then reopen Legion.")
    changes = Plan(intent, dry_run=dry_run)
    file = settings_path(home)
    origin = _plugins.Source.resolve(source, ref, source_explicit)
    catalog = load_catalog(origin.checkout or origin.location, origin.ref)
    settings = _load_settings(home)
    changes.source_label = _source_label(origin)
    roots: list[Copy] = []
    if intent == "setup":
        agents = list(settings.agents)
        requested = None
        if account_tool is not None:
            catalog_tool(catalog, account_tool)
            requested = _account_request(home, settings, account_tool, account_id)
            agents = [agent for agent in agents if agent.id != requested.id] + [requested]
        pending_plugin = _setup_steps(changes, home, catalog.tools, agents, origin, roots, requested)
        if requested is not None:
            changes.notices.extend(first_guardian_offer(home))
        else:
            _first_guardian_step(changes, home, guardian, preview=not finishing)
        if knowledge is not None:
            line = f"Turn knowledge {'on' if knowledge else 'off'}"
            changes.steps.append(Step(line, "knowledge", file.parent, partial(_set_knowledge, home, catalog, knowledge)))
        enabled = knowledge if knowledge is not None else settings.knowledge_enabled
        _knowledge_steps(changes, home, catalog.tools, agents, catalog.wiki, enabled, only_changes=finishing)
        uv = _uv_tool.find_uv()
        existing = _uv_tool.installed_version(uv) if uv else None
        expected = _newest(roots)[0] if roots else _uv_tool.plugin_version(PLUGIN_ROOT)
        if pending_plugin or existing != expected or (uv and _uv_tool.path_missing(uv)):
            changes.steps.append(_command_step(home, roots, changes, fallback=not agents))
        return changes

    _installation_steps(changes, home, catalog, settings, origin, roots, updating=intent == "update", rollback=self_update)
    if self_update:
        for step in changes.steps:
            step.stop_on_failure = True
    return changes


def _load_settings(home: Path, notices: list[str] | None = None) -> PersonalisationSettings:
    file = settings_path(home)
    try:
        return _settings_io.load_unchecked(home) if file.exists() else _settings_io.load_or_empty(home)
    except _settings_io.SettingsError as error:
        if notices is None:
            raise LifecycleError(f"Fix invalid settings in {file}: {error}") from error
        reason = " ".join(str(error).split()).split("; ", 1)[0]
        notices.append(f"skip: account folders (settings invalid: {reason})")
        return PersonalisationSettings.model_validate_json(_settings_io.EMPTY)


def _source_label(source: _plugins.Source) -> str:
    if source.checkout:
        return str(source.checkout)
    if source.location == DEFAULT_SOURCE and source.ref == "release" and not source.explicit:
        return f"{source.location} (stable for new registrations; existing targets use their registered marketplace)"
    return f"{source.location} ({'main' if source.ref == 'main' else 'stable'})"


def _installation_steps(changes: Plan, home: Path, catalog: ToolsCatalog, settings: PersonalisationSettings, source: _plugins.Source, roots: list[Copy], *, updating: bool, rollback: bool) -> None:
    dry_run = changes.dry_run
    copies: list[Copy] = []
    release = cache(stable_version) if rollback else None
    for entry in catalog.tools:
        folders = _targets.folders(home, entry, settings.agents)
        if not any(command for _, command in folders):
            changes.notices.extend((f"skip: {entry.id} (not installed)", entry.install_hint))
        for folder, command in folders:
            version = _targets.installed_version(folder, entry) or "not installed"
            line = f"{changes.name.capitalize()} legion for {entry.id} in {folder} ({version})"
            if command is None:
                changes.steps.append(Step(line, entry.id, folder, partial(_removal_error, LifecycleError(f"{entry.id} command is missing"))))
                continue
            target = entry.model_copy(update={"command": command})
            try:
                prepared = _plugins.installation_steps(target, folder, source, updating=updating, stable_version=release)
            except CatalogError:
                raise  # A failed preflight leaves the running overseer available.
            except ERRORS as error:
                changes.steps.append(Step(line, entry.id, folder, partial(_removal_error, error)))
                continue
            before, arguments = prepared
            if before:
                copies.append(before)
            action = partial(_install_plugin, target, folder, source, roots, dry_run=dry_run, updating=updating, prepared=prepared)
            changes.steps.append(Step(line, entry.id, folder, action, needs_yes=bool(arguments)))
    fallback = not changes.steps
    if fallback:
        changes.notices.insert(0, "No coding CLI is installed. Run legion setup to install one.")
        if source.explicit and not source.checkout:
            changes.source_label = (changes.source_label or str(source.location)) + " (no available CLI for this marketplace; the command uses the bundled copy)"
    if updating:
        _knowledge_steps(changes, home, catalog.tools, settings.agents, catalog.wiki, settings.knowledge_enabled, only_changes=rollback)
    uv = _uv_tool.find_uv()
    checkout_root = source.checkout / "plugins/legion" if source.checkout else None
    expected_root = checkout_root or (_newest(copies)[1] if copies else PLUGIN_ROOT)
    receipt = f"{checkout_root}\n{source.digest}" if checkout_root else None
    command_needed = uv is None or _uv_tool.replacement_needed(uv, expected_root, home, receipt) or (not updating and _uv_tool.path_repair_needed(uv))
    changes.steps.append(_command_step(home, roots, changes, fallback=fallback, checkout_root=checkout_root, receipt=receipt, needed=command_needed, updating=updating, rollback=rollback))
    if not any(step.needs_yes for step in changes.steps):
        changes.steps.clear()
        changes.notices.clear()
        if updating:
            changes.summary = "Nothing to do. Legion is already up to date."
        else:
            changes.summary = "Nothing to do. Legion is already installed for the available targets."


def _removal_targets(home: Path, catalog: ToolsCatalog, settings: PersonalisationSettings) -> Iterator[tuple[CatalogTool, Path, str | None, PluginPin | None]]:
    wiki_folders = {(agent.tool, _targets.folder_key(_targets.account_folder(home, agent))) for agent in settings.agents} if settings.knowledge_enabled else set()
    for entry in catalog.tools:
        for folder, command in _targets.folders(home, entry, settings.agents):
            with_wiki = (entry.id, _targets.folder_key(folder)) in wiki_folders and not _targets.is_default_folder(home, entry, folder)
            yield entry, folder, command, catalog.wiki if with_wiki else None


def uninstall(home: Path, *, purge: bool, dry_run: bool, yes: bool) -> int:
    changes = Plan("purge" if purge else "uninstall", dry_run=dry_run)
    catalog = load_catalog(DEFAULT_SOURCE, "release")
    settings = _load_settings(home, changes.notices)
    with ExitStack() as stop_cleanup:
        _uninstall_steps(changes, home, catalog, settings, stop_cleanup, purge=purge)
        return apply(changes, yes=yes, errors=ERRORS).exit_code


def _uninstall_steps(changes: Plan, home: Path, catalog: ToolsCatalog, settings: PersonalisationSettings, stop_cleanup: ExitStack, *, purge: bool) -> None:
    for entry, folder, command, pin in _removal_targets(home, catalog, settings):
        if command is None:
            changes.notices.append(f"skip: {entry.id} in {folder} (no command for this folder)")
            continue
        target = entry.model_copy(update={"command": command})
        for recipe in (None, pin) if pin else (None,):
            plugin = "llm-wiki" if recipe else "legion"
            line = f"Remove {plugin} for {entry.id} in {folder}"
            label = f"{entry.id} knowledge" if recipe else entry.id
            action: Callable[[Say], str]
            try:
                arguments = _plugins.removal_steps(target, folder, recipe)
            except ERRORS as error:
                action = partial(_removal_error, error)
            else:
                if not arguments:
                    changes.notices.append(f"skip: {plugin} for {entry.id} in {folder} (already done)")
                    continue
                action = partial(_remove_from, target, folder, arguments, changes.dry_run)
            changes.steps.append(Step(line, label, folder, action))

    legion = home / ".legion"
    hub = purge and os.path.lexists(legion / "knowledge")
    folders = _purge_folders(home, keep_hub=hub) if purge else []
    path_lines = _user_path.remove(home, purge, dry_run=True)
    uv_preview = _uv_tool.uninstall(home, dry_run=True)
    if not (changes.steps or folders or hub or path_lines or uv_preview):
        changes.notices.append(f"skip: {changes.name} (already done)")
        return

    stopped = bool(uv_preview) or (owner_path_safe(_stop_event.stop_path(home), home) and run_folder(home).is_dir())
    if stopped:

        def stop(_say: Say) -> str:
            if changes.dry_run:
                return "previewed"
            _uv_tool.stop_running(home)
            stop_cleanup.callback(_stop_event.clear_stop, home)
            return "stopped"

        changes.steps.insert(0, Step("Waiting for running Legion sessions to exit...", "sessions", home, stop, stop_on_failure=True))

    preview = [*path_lines, *uv_preview.lines[1:]] if uv_preview else path_lines
    if folders or hub:
        preview.append(f"Remove folder: {legion}")
    if hub:
        preview.append("Asked separately: the knowledge hub in ~/.legion/knowledge")
    line = "\n  ".join(preview) or "Finish uninstall"
    changes.steps.append(Step(line, "legion command", home, partial(_removal_handover, home, hub, stopped, stop_cleanup, purge=purge, dry_run=changes.dry_run)))


def _removal_error(error: Exception, _say: Say) -> str:
    raise error


def _remove_from(entry: CatalogTool, folder: Path, arguments: list[list[str]], dry_run: bool, say: Say) -> str:
    for command in arguments:
        _plugins.run_step(entry, command, folder, dry_run, say)
    return "previewed" if dry_run else "removed"


def _removal_handover(home: Path, hub: bool, stopped: bool, stop_cleanup: ExitStack, say: Say, *, purge: bool, dry_run: bool) -> str | StepResult:
    if dry_run:
        return "previewed"
    for line in _user_path.remove(home, purge):
        say(line)
    with_knowledge = False
    if hub:
        with suppress(click.Abort):
            with_knowledge = click.confirm("Also delete the knowledge hub in ~/.legion/knowledge? [y/N]", default=False, prompt_suffix=" ", show_default=False)
    if with_knowledge:
        lines: list[str] = []
        _knowledge_hub.purge(home, lines)
        for line in lines:
            say(line)
    remaining = _purge_folders(home, keep_hub=hub and not with_knowledge) if purge else []
    result = _uv_tool.uninstall(home, stopped=stopped, purge=remaining, progress=say)
    if result is None:
        return "already done"
    stop_cleanup.pop_all()  # The uv handover owns the stop file now.
    return StepResult("removal scheduled" if result.state == "scheduled" else "removed", result.lines[-1])


def _purge_folders(home: Path, *, keep_hub: bool) -> list[Path]:
    legion = home / ".legion"
    if not os.path.lexists(legion):
        return []
    # Handover removes a linked Legion folder as a link.
    if is_reparse(legion) or not keep_hub:
        return [legion]
    return [child for child in legion.iterdir() if child.name != "knowledge"]


def _install_plugin(
    entry: CatalogTool,
    folder: Path,
    source: _plugins.Source,
    roots: list[Copy],
    say: Say,
    *,
    dry_run: bool = False,
    updating: bool = False,
    prepared: _plugins.Installation | None = None,
) -> str:
    copy, result = _plugins.install(entry, folder, source, dry_run, say, updating=updating, prepared=prepared)
    if copy:
        roots.append(copy)
    return result


def _newest(roots: list[Copy]) -> Copy:
    return max(roots, key=cmp_to_key(lambda left, right: compare_versions(left[0], right[0])))


def _command_step(
    home: Path, roots: list[Copy], changes: Plan, *, fallback: bool, checkout_root: Path | None = None, receipt: str | None = None, needed: bool = True, updating: bool = False, rollback: bool = False
) -> Step:
    line = "Refresh the legion command with uv (running Legion sessions end before replacement)"
    if not updating:
        line += " and put uv's tool folder on your PATH if needed"
    if _uv_tool.find_uv() is None:
        line += ". " + _uv_tool.UV_MISSING

    def run(say: Say) -> str | StepResult:
        if not (roots or fallback or changes.dry_run):
            return "skipped (no successful plugin copy)"
        root = checkout_root or (_newest(roots)[1] if roots else PLUGIN_ROOT)
        version = _uv_tool.plugin_version(root)
        outcome = _uv_tool.install(root, home, dry_run=changes.dry_run, update_shell=not updating, updating=updating, progress=say, receipt=receipt, rollback=rollback)
        if outcome.state in ("previewed", "already done"):
            for line in outcome.lines:
                say(line)
            return outcome.state
        result = outcome.state
        if result == "scheduled":
            result = f"replacement scheduled. See {home / _uv_tool.HANDOVER_LOG}."
        elif result == "installed":
            result = f"installed ({version})"
        return StepResult(result, outcome.lines[-1])

    return Step(line, "legion command", home, run, needs_yes=needed)


def _account_request(home: Path, settings: PersonalisationSettings, tool: str, account_id: str | None) -> Agent:
    if account_id is None:
        account_id = _accounts.next_id(home, settings, tool)
    existing = next((agent for agent in settings.agents if agent.id == account_id), None)
    if existing is not None:
        if existing.tool != tool or existing.provider is not None:
            raise LifecycleError(f"account '{account_id}' already exists with other values")
        return existing
    _accounts.check_new_id(settings, account_id)
    return Agent.model_construct(id=account_id, tool=tool, config_dir=str(_accounts.new_folder(home, account_id)))


def _initialize_settings(home: Path, say: Say) -> str:
    with _settings_io.writer(home, require_existing=False):
        if settings_path(home).is_file():
            say("skip: settings (already done)")
            return "already done"
        _settings_io.save_locked(home, _settings_io.load_or_empty(home))
    return "created"


def _initialize_notes(home: Path, notes: Path, say: Say) -> str:
    with _settings_io.writer(home):
        if notes.is_file():
            say("skip: notes (already done)")
            return "already done"
        _generated.write_generated(notes, NOTES_TEMPLATE.read_text(encoding="utf-8-sig"), executable=False)
    return "created"


def _account_settings_changes(folder: Path, tool: ToolDescriptor) -> tuple[dict[str, object], bool, list[str]]:
    file = folder / "settings.json"
    try:
        data = json.loads(read_text(file)) if file.exists() else {}
    except ValueError as error:
        raise LifecycleError(f"cannot read {file}: {error}") from error
    if not isinstance(data, dict):
        raise LifecycleError(f"cannot read {file}: not a JSON object")

    rules = tool.allow_rules or []
    needs_rules = bool(rules) and _add_permission_rules(file, data, rules)
    changed = []
    for key, defaults in (tool.account_settings or {}).items():
        if key not in data:
            data[key] = defaults.copy()
            changed.append(key)
        elif isinstance(current := data[key], dict):
            missing = {name: value for name, value in defaults.items() if name not in current}
            if missing:
                current.update(missing)
                changed.append(key)
    return data, needs_rules, changed


def _add_permission_rules(file: Path, data: dict[str, object], rules: list[str]) -> bool:
    permissions = data.get("permissions")
    if permissions is None:
        permissions = data["permissions"] = {}
    if not isinstance(permissions, dict):
        raise LifecycleError(f"cannot read {file}: permissions is not an object")
    current = permissions.get("allow")
    if current is None:
        current = []
    if isinstance(current, str):
        current = [current]
    if not isinstance(current, list):
        raise LifecycleError(f"cannot read {file}: permissions.allow is not a list or a rule")
    missing = [rule for rule in rules if rule not in current]
    if not missing:
        return False
    permissions["allow"] = [*[rule for rule in current if rule], *missing]
    return True


def _pending_account_settings(folder: Path, tool: ToolDescriptor) -> tuple[bool, list[str]]:
    if not (tool.allow_rules or tool.account_settings):
        return False, []
    try:
        _, needs_rules, missing_settings = _account_settings_changes(folder, tool)
    except (OSError, ValueError):
        # Report the account settings error when applying the plan.
        return bool(tool.allow_rules), list(tool.account_settings or {})
    return needs_rules, missing_settings


def _install_cli(home: Path, entry: CatalogTool, say: Say) -> str:
    installer = _tool_install.ToolInstaller(home, _tool_install.current_platform(), True, say)
    if installer.install(entry.id) != 0:
        raise LifecycleError(f"{entry.id} install failed")
    _add_saved_folders()
    if _targets.account_command(home, entry, None) is None:
        raise LifecycleError(f"open a new terminal, then repeat setup for {entry.id}")
    return "available"


def _setup_steps(
    changes: Plan,
    home: Path,
    entries: list[CatalogTool],
    agents: list[Agent],
    source: _plugins.Source,
    roots: list[Copy],
    requested: Agent | None,
) -> bool:
    file = settings_path(home)
    notes = file.with_name("notes.md")
    if not file.is_file():
        changes.steps.append(Step(f"Create settings in {file}", "settings", file.parent, partial(_initialize_settings, home)))
    if not notes.is_file():
        changes.steps.append(Step(f"Create notes in {notes}", "notes", file.parent, partial(_initialize_notes, home, notes), needs_yes=False))

    by_tool = {entry.id: entry for entry in entries}
    missing_tools: set[str] = set()
    pending_plugin = False
    seen: set[tuple[str, str]] = set()
    for agent in agents:
        entry = by_tool[agent.tool]
        folder = _targets.account_folder(home, agent)
        key = agent.tool, _targets.folder_key(folder)
        requested_here = agent is requested
        if key in seen and not requested_here:
            continue
        seen.add(key)
        command = _targets.account_command(home, entry, agent.command)
        if command is None and agent.command is None and entry.id not in missing_tools:
            missing_tools.add(entry.id)
            hints = ", ".join(_tool_install.install_hints(entry.id, _tool_install.current_platform()))
            changes.steps.append(Step(f"Install {entry.id} ({hints})", entry.id, home, partial(_install_cli, home, entry)))
        target = entry.model_copy(update={"command": command}) if command is not None else entry
        try:
            copy = _plugins.registered_copy(target, folder) if command is not None else None
        except ERRORS:
            copy = None  # The account step reports the listing failure during apply.
        tool = _accounts.get_tool(agent.tool)
        rules = tool.allow_rules or []
        defaults = tool.account_settings or {}
        needs_rules, missing_settings = _pending_account_settings(folder, tool)
        if copy and command is not None and not requested_here:
            roots.append(copy)
            if not needs_rules and not missing_settings:
                changes.notices.extend(f"skip: {key} in {folder} (already done)" for key in defaults)
                continue
        pending_plugin |= copy is None or requested_here
        actions = []
        if requested_here:
            actions.append(f"Add {agent.id} ({entry.id}) in {folder}")
        if copy is None:
            actions.append(f"Install legion for {entry.id} in {folder}")
        if needs_rules:
            actions.append(f"Allow {', '.join(rules)} in {folder / 'settings.json'}")
        if missing_settings:
            actions.append(f"Set defaults for {', '.join(missing_settings)} in {folder / 'settings.json'}")
        if not actions:
            actions.append(f"Check the command for {agent.id} in {folder}")
        action = partial(_setup_account, home, agent, entry, requested_here, tool, source, roots)
        changes.steps.append(Step(" and ".join(actions), agent.id, folder, action))
    return pending_plugin


def _communication(notes: Path, *, fallback: Path | None = None) -> str:
    try:
        with notes.open(encoding="utf-8-sig", newline="") as stream:
            text = stream.read()
    except FileNotFoundError:
        return _communication(fallback) if fallback is not None else ""
    except UnicodeError as error:
        raise LifecycleError(f"Cannot read {notes} as UTF-8") from error
    start = None
    level = 0
    for heading in re.finditer(r"^ {0,3}(#{1,6})[ \t]+([^\r\n]*)", text, re.MULTILINE):
        depth = len(heading[1])
        if start is not None:
            if depth <= level:
                return text[start : heading.start()]
        elif re.sub(r"[ \t]+#+[ \t]*$", "", heading[2]).strip() == "Communication":
            start, level = heading.start(), depth
    return text[start:] if start is not None else ""


def first_guardian_offer(home: Path) -> list[str]:
    try:
        guardians, _ = scan_guardians(home)
    except (OSError, ValueError):
        return []
    return [] if guardians else [f"  Create Guardian {DEFAULT_GUARDIAN}", NEEDS_SETUP]


def _create_first_guardian(home: Path, guardian: str, notes: Path, say: Say) -> str:
    lock = run_folder(home) / "guardians.lock"
    if not owner_path_safe(lock, home):
        raise LifecycleError("guardians.lock is linked; use a real file and folder")
    try:
        with FileLock(lock):
            if scan_guardians(home)[0]:
                say(GUARDIAN_DONE)
                return "already done"
            section = _communication(notes)
            profile = create_guardian(home, guardian, f"# {guardian}\n" + (f"\n{section}" if section else ""))
    except ValueError as error:
        raise LifecycleError(str(error)) from error
    if section:
        say(f"Copied from notes:\n{section}")
    return f"created {profile.name}"


def _first_guardian_step(changes: Plan, home: Path, guardian: str, *, preview: bool) -> None:
    try:
        if scan_guardians(home)[0]:
            changes.notices.append(GUARDIAN_DONE)
            return
        profile = guardian_profile(home, guardian)
    except ValueError as error:
        raise LifecycleError(str(error)) from error
    notes = settings_path(home).with_name("notes.md")
    if preview and (section := _communication(notes, fallback=NOTES_TEMPLATE)):
        changes.notices.append(f"Communication to copy into {guardian}:\n{section}")
    changes.steps.append(Step(f"Create Guardian {guardian}", "first guardian", profile.parent, partial(_create_first_guardian, home, guardian, notes)))


def _setup_account(
    home: Path,
    agent: Agent,
    entry: CatalogTool,
    requested: bool,
    tool: ToolDescriptor,
    source: _plugins.Source,
    roots: list[Copy],
    say: Say,
) -> str:
    folder = _targets.account_folder(home, agent)
    command = _targets.account_command(home, entry, agent.command)
    if command is None:
        raise LifecycleError(f"{entry.id} command is missing; run legion setup once it is available")
    guidance = ""
    if requested:
        if _uv_tool.find_uv() is None:
            raise LifecycleError(_uv_tool.UV_MISSING)
        for line in _accounts.add_subscription(home, agent.id, agent.tool):
            say(line)
            if line.startswith("Log in once:"):
                guidance = " | log in:" + line.removeprefix("Log in once:")
    if tool.allow_rules or tool.account_settings:
        data, needs_rules, changed = _account_settings_changes(folder, tool)
        if needs_rules or changed:
            _generated.write_generated(folder / "settings.json", json.dumps(data, indent=2, ensure_ascii=False) + "\n", executable=False)
        if tool.allow_rules and not needs_rules:
            say(f"skip: permission rules in {folder} (already done)")
        for key in tool.account_settings or {}:
            if key not in changed:
                say(f"skip: {key} in {folder} (already done)")
    entry = entry.model_copy(update={"command": command})
    copy = _plugins.registered_copy(entry, folder)
    if copy:
        roots.append(copy)
        say(f"skip: legion in {folder} (already done)")
        return f"already done{guidance}"
    return _install_plugin(entry, folder, source, roots, say) + guidance


def _set_knowledge(home: Path, catalog: ToolsCatalog, choice: bool, say: Say) -> str:
    with _settings_io.writer(home, require_existing=False):
        settings = _settings_io.load_or_empty(home)
        if settings.knowledge_enabled == choice:
            say(f"skip: knowledge {'enabled' if choice else 'declined'} (already done)")
            return "already done"
        if not choice and settings.knowledge_enabled:
            for entry, folder, command, pin in _removal_targets(home, catalog, settings):
                if pin is None:
                    continue
                if command is None:
                    say(f"skip: knowledge: {entry.id} in {folder} (no command for this folder)")
                    continue
                target = entry.model_copy(update={"command": command})
                _remove_from(target, folder, _plugins.removal_steps(target, folder, pin), False, say)
        settings.knowledge_enabled = choice
        _settings_io.save_locked(home, settings)
    return "enabled" if choice else "declined"


def _with_knowledge(home: Path, run: Callable[[], str], say: Say) -> str:
    with _settings_io.writer(home, require_existing=False):
        if not _settings_io.load_or_empty(home).knowledge_enabled:
            say("skip: knowledge (off)")
            return "off"
        return run()


def _knowledge_steps(changes: Plan, home: Path, entries: list[CatalogTool], agents: list[Agent], pin: PluginPin | None, enabled: bool | None, *, only_changes: bool = False) -> None:
    if not enabled or pin is None:
        return

    def hub(say: Say) -> str:
        def initialize() -> str:
            lines: list[str] = []
            try:
                return "ready" if _knowledge_hub.initialize(home, lines) else "already done"
            finally:
                for line in lines:
                    say(line)

        return _with_knowledge(home, initialize, say)

    folder = home / ".legion/knowledge"
    if not changes.dry_run and (not only_changes or _knowledge_hub.hub_status(home) != "ready"):
        changes.steps.append(Step(f"Prepare the knowledge hub in {folder}", "knowledge hub", folder, hub, needs_yes=False))

    def wiki(agent: Agent, entry: CatalogTool, folder: Path, say: Say) -> str:
        def ensure() -> str:
            command = _targets.account_command(home, entry, agent.command)
            if command is None:
                raise LifecycleError(f"{entry.id} command is missing")
            target = entry.model_copy(update={"command": command})
            return _plugins.install(target, folder, _plugins.Source(pin.source, pin.tag), changes.dry_run, say, pin=pin)[1]

        if changes.dry_run:
            return ensure()
        return _with_knowledge(home, ensure, say)

    by_tool = {entry.id: entry for entry in entries}
    seen: set[tuple[str, str]] = set()
    for agent in agents:
        entry = by_tool[agent.tool]
        folder = _targets.account_folder(home, agent)
        key = agent.tool, _targets.folder_key(folder)
        if key not in seen and not _targets.is_default_folder(home, entry, folder):
            seen.add(key)
            if only_changes:
                command = _targets.account_command(home, entry, agent.command)
                if command is not None:
                    target = entry.model_copy(update={"command": command})
                    if not _wiki_needs_install(changes, target, folder, pin):
                        continue
            changes.steps.append(Step(f"Ensure llm-wiki for {agent.id} in {folder}", f"{agent.id} knowledge", folder, partial(wiki, agent, entry, folder)))


def _wiki_needs_install(changes: Plan, entry: CatalogTool, folder: Path, pin: PluginPin) -> bool:
    try:
        _, steps = _plugins.installation_steps(entry, folder, _plugins.Source(pin.source, pin.tag), pin=pin)
    except _plugins.PluginError:
        # A broken Legion copy can also break the wiki listing.
        if changes.name == "setup" and any(step.needs_yes and same_path(step.folder, folder) for step in changes.steps):
            return False
        raise
    return bool(steps)


def first_run(home: Path, *, list_guardian: bool = True) -> None:
    stamp = home / ".legion/version"
    if not run_folder(home).is_dir() and not stamp.exists():
        return
    try:
        version = _uv_tool.plugin_version(PLUGIN_ROOT)
        if not owner_path_safe(stamp, home):
            raise LifecycleError(f"version stamp path contains a link: {stamp}")
        if stamp.is_file() and stamp.read_text(encoding="utf-8").strip() == version:
            return
        with saved_path():
            if settings_path(home).is_file():
                changes = plan(home, "setup", finishing=True)
                pending = [step for step in changes.steps if step.needs_yes and (list_guardian or step.target != "first guardian")]
                changes.steps = [step for step in changes.steps if not step.needs_yes]
                changes.notices.clear()
                changes.name = "finish"
                changes.source_label = None
                result = apply(changes, yes=True, errors=ERRORS) if changes.steps else None
                if pending:
                    if not changes.steps:
                        click.echo("Finish plan:")
                    for step in pending:
                        click.echo(f"  {step.line}")
                    click.echo(NEEDS_SETUP)
                if result and result.failures:
                    for target, failure in result.failures:
                        click.echo(f"First-run check: {target}: {failure}", err=True)
                    return
            _generated.write_generated(stamp, version + "\n", executable=False)
    except ERRORS as error:
        click.echo(f"First-run check: {' '.join(str(error).split())}", err=True)
