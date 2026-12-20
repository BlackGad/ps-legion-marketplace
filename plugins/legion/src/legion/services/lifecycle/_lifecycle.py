# Plan and apply changes to Legion installations and accounts.

import hashlib
import json
import os
import re
import sys
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass
from functools import cmp_to_key, partial
from pathlib import Path
from typing import Literal

import click

from legion.core._output import error_line, list_lines, sign_in_lines
from legion.core._apply import (
    Failure,
    Plan,
    Say,
    Step,
    StepResult,
    _approved,
    apply,
    apply_steps,
    approve_plan,
)
from legion.core import (
    _generated,
    _run,
    _settings_io,
    _stop_event,
)
from legion.core._home import (
    full_path,
    is_default_home,
    is_reparse,
    owner_path_safe,
    path_contains,
    resolve_directory,
    run_folder,
    same_path,
    settings_path,
)
from legion.core._plugin import DEFAULT_SOURCE, PLUGIN_ROOT, PackagedToolsError
from legion.core._settings_models import (
    Agent,
    CatalogTool,
    PersonalisationSettings,
    PluginPin,
    ToolDescriptor,
    ToolsCatalog,
    NAME_PATTERN,
    container_name,
    parse_worker,
    placement,
    resolve_worker,
)
from legion.core._skill_limits import load_skill, tool_label
from legion.core._validate import load_tool_descriptor, placement_refusal
from legion.services.accounts import _accounts, _launchers
from legion.services.accounts._profile import Profile, account_profile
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
    provisioning_tools,
)
from legion.services.repository._footprints import FootprintError
from legion.services.dispatch._security import SecurityError, container_folder
from legion.services.dispatch import DispatchError
from legion.services.workers import (
    WorkerError,
    _container,
    _deploy,
    _setup,
)

Intent = Literal["install", "update"]
Copy = tuple[str, Path]
NOTES_TEMPLATE = PLUGIN_ROOT / "skills/legion-personalisation/references/notes-template.md"
NEEDS_INSTALL = "Some steps need approval. Run legion install."
COMMAND_SECONDS = 180.0
COMMAND_TARGET = "legion command"
MEMBERS_KEEP_PLUGIN = "Running members keep their current plugin until they exit. Let them finish before updating."


class LifecycleError(ValueError):
    pass


ERRORS = (
    _run.CommandTimeoutError,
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
INSTALL_ERRORS = (*ERRORS, PackagedToolsError, SecurityError)


@contextmanager
def saved_path(*first: Path, worker_home: Path | None = None) -> Iterator[None]:
    before = os.environ.get("PATH")
    try:
        if worker_home is not None and sys.platform == "win32":
            for tool in provisioning_tools(_tool_install.load_tools()):
                windows = tool.install.windows
                if windows is None or windows.download.zip.kind != "zip":
                    continue
                root = worker_home / ".legion" / "tools" / tool.id
                program = _tool_install.portable_command(tool.install, root)
                if program is not None and program.is_file() and owner_path_safe(program, worker_home):
                    first = (program.parent, *first)
        if first:
            os.environ["PATH"] = os.pathsep.join([*(str(folder) for folder in first), *filter(None, (before or "").split(os.pathsep))])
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
    knowledge: bool | None = None,
    finishing: bool = False,
) -> Plan:
    updating = intent == "update"
    if updating:
        click.echo("Checking the update source...", err=True)
    home = full_path(home)
    if updating and not dry_run and sys.platform == "win32" and _stop_event.has_registered_ancestor(home):
        raise LifecycleError("Close this Legion session, run `legion update` from a terminal, then reopen Legion.")
    changes = Plan(intent, dry_run=dry_run)
    origin = _plugins.Source.resolve(source, ref, source_explicit)
    catalog = load_catalog(origin.checkout or origin.location, origin.ref)
    settings = _load_settings(home, references=finishing)
    label = _source_label(origin)
    if updating:
        click.echo(f"Source: {label}")
    else:
        changes.source_label = label
    roots: list[Copy] = []
    if not updating:
        _home_steps(changes, home)
    _installation_steps(changes, home, catalog, settings, origin, roots, knowledge=knowledge, finishing=finishing)
    return changes


def _load_settings(home: Path, notices: list[str] | None = None, *, references: bool = False) -> PersonalisationSettings:
    file = settings_path(home)
    try:
        return _settings_io.load_or_empty(home, references=references)
    except _settings_io.SettingsError as error:
        if notices is None:
            if isinstance(error, _settings_io.OldChannelRowsError):
                raise
            raise LifecycleError(f"Fix invalid settings in {file}: {str(error).rstrip('.')}. Run legion status for settings checks.") from error
        reason = " ".join(str(error).split()).split("; ", 1)[0]
        notices.append(f"skip: account folders (settings invalid: {reason})")
        return PersonalisationSettings.model_validate_json(_settings_io.EMPTY)


def _source_label(source: _plugins.Source) -> str:
    if source.checkout:
        return str(source.checkout)
    if source.location == DEFAULT_SOURCE and source.ref == "release" and not source.explicit:
        return f"{source.location} (stable for new registrations; existing targets use their registered marketplace)"
    return f"{source.location} ({'main' if source.ref == 'main' else 'stable'})"


def _update_target(home: Path, entry: CatalogTool, folder: Path, settings: PersonalisationSettings) -> _plugins.UpdateTarget:
    account = next(
        (agent.id for agent in _targets.local_accounts(entry, settings) if _targets.folder_key(_targets.account_folder(home, agent)) == _targets.folder_key(folder)),
        None,
    )
    name = f"{account} ({folder})" if account else str(folder)
    return _plugins.UpdateTarget(tool_label(entry.id), name, partial(click.echo, err=True))


def _failed_check(changes: Plan, target: _plugins.UpdateTarget, error: Exception) -> None:
    reason = " ".join(str(error).split())
    target.say(f"{target.label} check failed. {reason.rstrip('.')}.")
    changes.failures.append(Failure(target.label, reason))


def _install_hint(entry: CatalogTool) -> str:
    tool = load_tool_descriptor(entry.id)
    platform = _tool_install.current_platform()
    if platform == "windows":
        return entry.install_hint
    if tool is None:
        return ""
    recipe = tool.install.macos if platform == "macos" else tool.install.linux
    if recipe.commands:
        return "\n".join(_run.display_command(command) for command in recipe.commands)
    return recipe.docs


PREREQUISITE_NAMES = {"winget": "Windows Package Manager (WinGet)", "brew": "Homebrew"}


# Prefer an existing CLI, then one Legion can install.
def _tool_availability(tool: ToolDescriptor, platform: str, *, rejected: bool) -> tuple[str, int]:
    if rejected:
        return "Install a supported version first.", 2
    if tool.fixed_profile and (check := getattr(load_skill(tool.id, "plan.py"), "check_install", None)) and (problem := check()):
        return problem, 2
    if _tool_install.command_available(tool.command) or _launchers.local_bin_command(tool.command):
        return "Found on this computer", 0
    if tool.plugin_from:
        return f"Install {tool.command} for the shared plugin first.", 2
    recipe = tool.install
    if platform == "windows":
        windows = recipe.windows
        if windows is None:
            return "No install recipe for this system.", 2
        npm = windows.npm_when_available
        executable = npm.command[0] if npm and _tool_install.command_available(npm.check) else "winget"
        if not _tool_install.command_available(executable):
            return f"Install {PREREQUISITE_NAMES.get(executable, executable)} first", 2
    else:
        unix = recipe.macos if platform == "macos" else recipe.linux
        if not unix.commands:
            return (f"Install it first using {unix.docs}." if unix.docs else "No install recipe for this system."), 2
        missing = [need for need in unix.needs if not _tool_install.command_available(_tool_install.find_recipe(need).check[0])]
        executable = unix.commands[0][0]
        if executable not in missing and not _tool_install.command_available(executable):
            missing.append(executable)
        if missing:
            names = ", ".join(PREREQUISITE_NAMES.get(need, need) for need in missing)
            return f"Install {names} first", 2
    return "Legion can install it", 1


def account_guidance(
    tools: list[ToolDescriptor], *, home: Path | None = None, rejected_tools: set[str] | None = None, legion: str = "legion", adding_local: bool = False, allow_fixed: bool = True
) -> list[str]:
    lines = [
        "Next: add a local account" if adding_local else "Next: add your first account",
        "  An account lets Legion use one AI subscription that you sign in to yourself.",
        "",
    ]
    rows = []
    platform = _tool_install.current_platform()
    rejected_tools = rejected_tools or set()
    example = None
    best_rank = 2
    default_home = home is None or is_default_home(home)
    for tool in tools:
        if tool.fixed_profile and not (allow_fixed and default_home and tool.can_lead("local")):
            continue
        description, rank = _tool_availability(tool, platform, rejected=(tool.plugin_from or tool.id) in rejected_tools)
        rows.append((tool.id, tool.title, description))
        if rank < best_rank:
            example, best_rank = tool.id, rank
    if rows:
        lines.extend("  " + line for line in list_lines("Tools you can use", rows))
    lines.extend(["", f"  {legion} account add <tool> <name>"])
    if example is not None:
        lines.append(f"  Example: {legion} account add {example} {example}-personal")
    lines.extend(["", "  Start the name with a lowercase letter. Use lowercase letters, digits and hyphens."])
    return lines


def _installation_steps(
    changes: Plan, home: Path, catalog: ToolsCatalog, settings: PersonalisationSettings, source: _plugins.Source, roots: list[Copy], *, knowledge: bool | None, finishing: bool
) -> None:
    updating = changes.name == "update"
    copies: list[Copy] = []
    plugins_may_change = False
    has_targets = False
    skipped: list[str] = []
    knowledge_agents = settings.agents
    for entry in provisioning_tools(catalog.tools):
        account_folders: dict[str, bool] = {}
        profile_folders: set[str] = set()
        if not updating:
            for agent in _targets.local_accounts(entry, settings):
                key = _targets.folder_key(_targets.account_folder(home, agent))
                account_folders[key] = account_folders.get(key, False) or agent.command is None
                if agent.tool == entry.id:
                    profile_folders.add(key)
        folders = _targets.folders(home, entry, settings, include_stock=not finishing)
        show_probe = updating or any(command and _targets.installed_version(folder, entry) is None for folder, command in folders)
        problem = None if finishing else _targets.stock_problem(entry, partial(click.echo, err=True) if show_probe else None)
        stock_command = _targets.account_command(home, entry, None)
        if problem:
            changes.rejected_tools.add(entry.id)
            skipped.extend(filter(None, (f"skip: {entry.id} ({problem})", _install_hint(entry))))
            unsuitable = {agent.id for agent in _targets.local_accounts(entry, settings) if agent.command is None}
            knowledge_agents = [agent for agent in knowledge_agents if agent.id not in unsuitable]
            folders = _targets.folders(home, entry, settings, include_stock=False)
        offered_folders: set[str] = set()
        if not problem and any(account_folders.values()) and stock_command is None:
            offered_folders = {key for key, uses_stock in account_folders.items() if uses_stock}
            changes.steps.append(_cli_step(home, entry))
            stock = _targets.default_folder(home, entry)
            if not finishing and stock is not None and _targets.folder_key(stock) not in account_folders:
                folders.insert(0, (stock, None))
                offered_folders.add(_targets.folder_key(stock))
        elif not problem and not updating and not any(command for _, command in folders):
            changes.notices.extend(filter(None, (f"skip: {entry.id} (not installed)", _install_hint(entry))))
        has_targets |= bool(folders)
        for folder, command in folders:
            key = _targets.folder_key(folder)
            target = _update_target(home, entry, folder, settings) if updating else None
            reason = problem if command == stock_command else None
            if command is None and key not in offered_folders:
                retry = ". Check this account's command and retry" if updating else ". Check the configured command"
                reason = f"{entry.id} command is missing{retry}"
            if reason:
                if target:
                    _failed_check(changes, target, LifecycleError(reason))
                else:
                    changes.failures.append(Failure(entry.id, reason, folder))
                continue
            tool = entry.model_copy(update={"command": command}) if command else entry
            if target:
                changed = _plan_update_plugin(changes, tool, folder, source, roots, copies, target)
            else:
                profile = account_profile(home, folder, _accounts.get_tool(entry.id)) if key in profile_folders else None
                changed = _plan_install_plugin(changes, home, tool, folder, profile, source, roots, copies, pending_cli=command is None)
            plugins_may_change |= changed
    enabled = settings.knowledge_enabled if knowledge is None else knowledge
    if not updating and knowledge is not None:
        _plan_knowledge_choice(changes, home, settings, catalog, knowledge)
    _knowledge_steps(changes, home, catalog.tools, settings, knowledge_agents, catalog.wiki, enabled)
    _plan_command(changes, home, source, roots, copies, fallback=not has_targets and not changes.failures, plugins_may_change=plugins_may_change, finishing=finishing)
    # Keep failed version checks visible even when the command is already current.
    changes.notices.extend(skipped)


def _plan_install_plugin(
    changes: Plan,
    home: Path,
    tool: CatalogTool,
    folder: Path,
    profile: Profile | None,
    source: _plugins.Source,
    roots: list[Copy],
    copies: list[Copy],
    *,
    pending_cli: bool,
) -> bool:
    try:
        edits, notices = profile.changes("check") if profile else ([], [])
        prepared = None if pending_cli else _plugins.installation_steps(tool, folder, source)
    except _run.CommandTimeoutError:
        raise
    except INSTALL_ERRORS as error:
        changes.failures.append(Failure(tool.id, " ".join(str(error).split()), folder))
        return False

    needs_plugin = prepared is None or bool(prepared.commands)
    if prepared and (before := prepared.existing_copy):
        copies.append(before)
        if not needs_plugin:
            roots.append(before)
            changes.current_targets.add(tool.id)
            changes.notices.append(f"skip: legion {before[0]} in {folder} (already done)")
    if not (needs_plugin or edits):
        changes.notices.extend(f"skip: {notice} (already done)" for notice in notices)
        return False

    actions = edits
    if needs_plugin:
        version = _targets.installed_version(folder, tool)
        actions = [f"Install legion for {tool.id} in {folder} ({version or 'not installed'})", *edits]
    action = partial(_install_target, home, tool, folder, profile, source, roots, prepared=prepared)
    changes.steps.append(Step(" and ".join(actions), tool.id, folder, action))
    return needs_plugin


def _plan_update_plugin(changes: Plan, tool: CatalogTool, folder: Path, source: _plugins.Source, roots: list[Copy], copies: list[Copy], target: _plugins.UpdateTarget) -> bool:
    try:
        prepared = _plugins.installation_steps(tool, folder, source, updating=True, target=target)
    except _run.CommandTimeoutError:
        raise
    except ERRORS as error:
        _failed_check(changes, target, error)
        return False
    before = prepared.existing_copy
    if before:
        copies.append(before)
    needs_plugin = bool(prepared.commands)
    line = f"{'Update' if before else 'Install'} the {target.tool} plugin for {target.name}."
    progress = f"{'Updating' if before else 'Installing'} the {target.tool} plugin for {target.name}..." if needs_plugin else None
    action = partial(_install_plugin, tool, folder, source, roots, updating=True, prepared=prepared, target=target)
    changes.steps.append(Step(line, target.label, folder, action, needs_yes=needs_plugin, progress=progress))
    return needs_plugin


def _plan_knowledge_choice(changes: Plan, home: Path, settings: PersonalisationSettings, catalog: ToolsCatalog, choice: bool) -> None:
    if choice == settings.knowledge_enabled:
        changes.notices.append(f"skip: knowledge {'enabled' if choice else 'off'} (already done)")
        return
    if not choice:
        _plan_knowledge_removals(changes, home, catalog, settings)
    line = f"Turn knowledge {'on' if choice else 'off'}"
    changes.steps.append(Step(line, "knowledge", settings_path(home).parent, partial(_set_knowledge, home, choice)))


def _plan_knowledge_removals(changes: Plan, home: Path, catalog: ToolsCatalog, settings: PersonalisationSettings) -> None:
    pin = catalog.wiki
    if pin is None:
        return
    for removal in _removal_targets(home, catalog, settings):
        if (account := removal.wiki_account) is None:
            continue
        folder = removal.folder
        if removal.command is None:
            changes.notices.append(f"skip: {account} knowledge in {folder} (no command for this folder)")
            continue
        target = removal.tool.model_copy(update={"command": removal.command})
        line = f"Remove llm-wiki for {account} in {folder}"
        action: Callable[[Say], str]
        try:
            arguments = _plugins.removal_steps(target, folder, pin)
        except ERRORS as error:
            action = partial(_removal_error, _wiki_removal_error(error))
        else:
            if not arguments:
                changes.notices.append(f"skip: llm-wiki for {account} in {folder} (already done)")
                continue
            line += "\n  " + "\n  ".join(_plugins.command_line(target, args, folder) for args in arguments)
            action = partial(_remove_wiki, home, target, folder, arguments)
        changes.steps.append(Step(line, f"{account} knowledge", folder, action, stop_on_failure=True, progress=f"Removing llm-wiki for {account} in {folder}..."))


def _plan_command(changes: Plan, home: Path, source: _plugins.Source, roots: list[Copy], copies: list[Copy], *, fallback: bool, plugins_may_change: bool, finishing: bool) -> None:
    updating = changes.name == "update"
    if fallback and source.explicit and not source.checkout:
        if updating:
            changes.notices.append("The Legion command uses the bundled copy because no coding CLI can use the selected marketplace.")
        else:
            changes.source_label = (changes.source_label or str(source.location)) + " (no available CLI for this marketplace; the command uses the bundled copy)"
    if updating:
        click.echo("Checking the installed Legion command...", err=True)
    uv = _uv_tool.find_uv()
    checkout_root = source.checkout / "plugins/legion" if source.checkout else None
    expected_root = checkout_root or (_newest(copies)[1] if copies else PLUGIN_ROOT)
    receipt = f"{checkout_root}\n{source.digest}" if checkout_root else None
    try:
        command_needed = uv is None or _uv_tool.replacement_needed(uv, expected_root, home, receipt, updating=updating)
    except _run.CommandTimeoutError:
        raise _run.CommandTimeoutError("Update failed while checking the installed Legion command (timed out).") from None
    if updating and uv is not None and (command_needed or plugins_may_change):
        for warning in _uv_tool.dispatch_stop_warnings(home):
            click.echo(warning, err=True)
    if updating:
        if plugins_may_change or (command_needed and (fallback or copies)):
            step = _command_step(home, roots, fallback=fallback, checkout_root=checkout_root, receipt=receipt, updating=True)
            if plugins_may_change and checkout_root is None:
                step.line = "Install or refresh the Legion command from the resulting plugin version if needed."
            else:
                step.line = f"Replace the Legion command with version {_uv_tool.plugin_version(expected_root)}."
            if uv is None:
                step.line += f" {_uv_tool.UV_MISSING}"
            changes.steps.append(step)
        if not any(step.needs_yes for step in changes.steps):
            changes.steps.clear()
        elif _stop_event.running_members(home):
            click.echo(MEMBERS_KEEP_PLUGIN, err=True)
        return

    _plan_install_command(changes, home, roots, expected_root, checkout_root, receipt, uv, fallback=fallback, replace=command_needed, pending_plugins=plugins_may_change, finishing=finishing)


def _plan_install_command(
    changes: Plan,
    home: Path,
    roots: list[Copy],
    expected_root: Path,
    checkout_root: Path | None,
    receipt: str | None,
    uv: str | None,
    *,
    fallback: bool,
    replace: bool,
    pending_plugins: bool,
    finishing: bool,
) -> None:
    if uv is None:
        changes.failures.append(Failure(COMMAND_TARGET, _uv_tool.UV_MISSING, home))
        return
    if not (fallback or roots or pending_plugins):
        changes.notices.append("skip: legion command (no successful plugin copy)")
        return
    version = _uv_tool.plugin_version(expected_root)
    stamp_needed = not finishing and not _version_recorded(home, version) and not changes.failures
    if replace or pending_plugins or stamp_needed:
        step = _command_step(home, roots, fallback=fallback, checkout_root=checkout_root, receipt=receipt)
        repair_path = not (replace or pending_plugins) and _uv_tool.path_repair_needed(uv)
        if not replace and pending_plugins:
            step.line = "Refresh the legion command with uv if the resulting plugin copy requires it and put uv's tool folder on your PATH if needed"
        elif repair_path:
            step.line = "Put uv's tool folder on your PATH if needed"
        if not (replace or pending_plugins or repair_path):
            step.line = "Record the installed Legion version"
        elif not finishing and not changes.failures:
            step.line += " and record the installed version"
        if not finishing and changes.dry_run:
            outcome = _uv_tool.install(expected_root, home, dry_run=True, update_shell=True, progress=click.echo, receipt=receipt)
            if outcome.state == "previewed":
                step.line += "\n  " + "\n  ".join(outcome.lines)
        changes.steps.append(step)
    else:
        changes.current_targets.add(COMMAND_TARGET)
        changes.notices.append(f"skip: legion command {version} (already done)")
        if not finishing and (notice := _uv_tool.path_notice(uv, version)):
            changes.notices.append(notice)
        if not changes.failures:
            changes.notices.append("skip: version record (already done)")
    if not (changes.steps or changes.failures):
        changes.summary = "Nothing to do. Legion is already installed for the available targets."


@dataclass(frozen=True)
class _RemovalTarget:
    tool: CatalogTool
    folder: Path
    command: str | None
    wiki_account: str | None


def _removal_targets(home: Path, catalog: ToolsCatalog, settings: PersonalisationSettings) -> Iterator[_RemovalTarget]:
    wiki_accounts: dict[tuple[str, str], str] = {}
    if settings.knowledge_enabled:
        for agent in settings.agents:
            if placement(agent) == "local":
                wiki_accounts.setdefault((agent.tool, _targets.folder_key(_targets.account_folder(home, agent))), agent.id)
    for entry in provisioning_tools(catalog.tools):
        for folder, command in _targets.folders(home, entry, settings):
            account = wiki_accounts.get((entry.id, _targets.folder_key(folder)))
            wiki_account = account if account is not None and not _targets.is_default_folder(home, entry, folder) else None
            yield _RemovalTarget(entry, folder, command, wiki_account)


def uninstall(home: Path, *, purge: bool, dry_run: bool, yes: bool) -> int:
    _uv_tool.require_no_active_dispatches(home)
    changes = Plan("purge" if purge else "uninstall", dry_run=dry_run)
    catalog = load_catalog(DEFAULT_SOURCE, "release")
    settings = _load_settings(home, changes.notices)
    with ExitStack() as stop_cleanup:
        _uninstall_steps(changes, home, catalog, settings, stop_cleanup, purge=purge)
        return apply(changes, yes=yes, errors=ERRORS).exit_code


def _uninstall_steps(changes: Plan, home: Path, catalog: ToolsCatalog, settings: PersonalisationSettings, stop_cleanup: ExitStack, *, purge: bool) -> None:
    for removal in _removal_targets(home, catalog, settings):
        entry = removal.tool
        folder = removal.folder
        if removal.command is None:
            changes.notices.append(f"skip: {entry.id} in {folder} (no command for this folder)")
            continue
        target = entry.model_copy(update={"command": removal.command})
        pin = catalog.wiki if removal.wiki_account is not None else None
        for recipe in (None, pin) if pin else (None,):
            plugin = "llm-wiki" if recipe else "legion"
            line = f"Remove {plugin} for {entry.id} in {folder}"
            label = f"{entry.id} {'llm-wiki' if recipe else 'Legion'} plugin setup"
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

    stopped = bool(uv_preview) or owner_path_safe(_stop_event.stop_path(home), home)
    if stopped:

        def stop(_say: Say) -> str:
            if changes.dry_run:
                return "previewed"
            _uv_tool.stop_running(home, removing=True)
            stop_cleanup.callback(_stop_event.clear_stop, home)
            return "stopped"

        changes.steps.insert(0, Step("Stop running Legion sessions before removal", "sessions", home, stop, stop_on_failure=True, progress=_uv_tool.STOP_PROGRESS))

    preview = [*path_lines, *uv_preview.lines] if uv_preview else path_lines
    if folders or hub:
        preview.append(f"Remove folder: {legion}")
    if hub:
        preview.append("Asked separately: the knowledge hub in ~/.legion/knowledge")
    line = "\n  ".join(preview) or "Finish uninstall"
    changes.steps.append(Step(line, COMMAND_TARGET, home, partial(_removal_handover, home, hub, stopped, stop_cleanup, purge=purge, dry_run=changes.dry_run)))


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
    updating: bool = False,
    prepared: _plugins.Installation | None = None,
    target: _plugins.UpdateTarget | None = None,
) -> str:
    copy, result = _plugins.install(entry, folder, source, False, say, updating=updating, prepared=prepared, target=target)
    if copy:
        roots.append(copy)
    return result


def _newest(roots: list[Copy]) -> Copy:
    return max(roots, key=cmp_to_key(lambda left, right: compare_versions(left[0], right[0])))


def _command_step(home: Path, roots: list[Copy], *, fallback: bool, checkout_root: Path | None = None, receipt: str | None = None, updating: bool = False) -> Step:
    line = "Refresh the legion command with uv (running Legion sessions end before replacement)"
    if not updating:
        line += " and put uv's tool folder on your PATH if needed"

    def run(say: Say) -> str | StepResult:
        if not (roots or fallback):
            return StepResult("skipped (no successful plugin copy)", ready=False)
        root = checkout_root or (_newest(roots)[1] if roots else PLUGIN_ROOT)
        version = _uv_tool.plugin_version(root)
        outcome = _uv_tool.install(root, home, update_shell=not updating, updating=updating, progress=say, receipt=receipt)
        if outcome.state == "already done":
            if not updating:
                for line in outcome.lines:
                    say(line)
            return outcome.state
        result = outcome.state
        if result == "not on PATH":
            say(outcome.lines[-1])
        if result == "scheduled" and not updating:
            result = f"replacement scheduled. See {home / _uv_tool.HANDOVER_LOG}."
        elif result == "installed":
            result = f"installed ({version})"
        summary = outcome.lines[-1] if updating or outcome.state == "scheduled" else None
        return StepResult(result, summary, ready=outcome.state != "scheduled")

    return Step(line, COMMAND_TARGET, home, run)


def add_account(home: Path, tool_id: str, account: str | None, worker: str, *, yes: bool, source: str | None, legion: str = "legion", approval: str | None = None) -> int:
    errors = (*INSTALL_ERRORS, WorkerError, DispatchError, ValueError)
    options = f" --source {_generated.owner_shell_literal(source)}" if source is not None else ""

    def operand(value: str) -> str:
        return value if re.fullmatch(NAME_PATTERN, value) else _generated.owner_shell_literal(value)

    destination, alias = parse_worker(worker)
    placement_flag = ""
    if alias is not None:
        placement_flag = f" --remote {operand(alias)}"
    elif destination == "container":
        placement_flag = f" --container {container_name(worker) or 'default'}"

    def add_command(account_id: str | None) -> str:
        selected_id = f" {operand(account_id)}" if account_id is not None else ""
        return f"{legion} account add {operand(tool_id)}{selected_id}{placement_flag}{options}"

    retry = add_command(account)
    changes = Plan("add")
    binding: list[str] = []
    try:
        with saved_path():
            tool = _accounts.get_tool(tool_id)
            if (alias is None or tool.fixed_profile) and (reason := placement_refusal(tool, destination)):
                raise LifecycleError(reason)
            settings = _settings_io.load_or_empty(home)
            if alias is not None:
                if source is not None:
                    raise WorkerError("SSH workers install Legion from the release or main archive.")
                click.echo(f"Checking SSH worker {alias}...", err=True)
                existing = _accounts.ssh_add_target(settings, account, tool.id, alias)
                target = _deploy.inspect(home, settings, alias, [tool.id], account_tool=tool.id)
                account = _accounts.remote_add_plan(home, settings, tool, account, existing, target, changes, binding)
                if changes.steps:
                    changes.summary = "\n".join(sign_in_lines(legion, account))
                retry = add_command(account)
                return _apply_account_plan(changes, retry, binding, yes=yes, approval=approval, errors=errors, remote=True)
            account = account or _accounts.next_id(home, settings, tool_id)
            agent = _accounts.profile_request(home, settings, tool_id, account, worker if destination == "container" else None)
            binding.append(agent.model_dump_json())
            if tool.fixed_profile:
                _fixed_profile_steps(changes, home, settings, tool, agent, source)
                changes.summary = f"\nOpen {tool.title} and sign in there."
            else:
                _profile_add_steps(changes, home, settings, tool, agent, source)
                changes.summary = "\n" + "\n".join(sign_in_lines(legion, account))
            _notes_step(changes, home)
            code = _apply_account_plan(changes, add_command(account), binding, yes=yes, approval=approval, errors=errors)
    except _accounts.OccupiedContainerFolderError as error:
        click.echo(f"{error_line(str(error))} Retry: {add_command(None)}", err=True)
        return 1
    except _accounts.RemoteProvisionError as error:
        click.echo(f"{error_line(str(error))} Retry: {retry}", err=True)
        return 1
    except errors as error:
        message = error_line(str(error))
        if alias is None:
            message += f" Retry: {retry}"
        click.echo(message, err=True)
        return 1
    if code:
        click.echo(f"Retry: {retry}", err=True)
    return code


def remote_deploy(home: Path, alias: str, tools: list[str], ref: str, *, yes: bool, legion: str, approval: str | None) -> int:
    errors = (*ERRORS, DispatchError, WorkerError, ValueError)
    try:
        target = _deploy.inspect(home, _settings_io.load_or_empty(home), alias, tools, ref)
        version = target.before.version or "unavailable"
        protocol = target.protocol if target.protocol is not None else "unavailable"
        changes = Plan("deploy", notices=[f"Prepare SSH worker {alias} ({target.probe.system}, Legion {version}, protocol {protocol})."])
        changes.notices.extend(_setup.PREPARATION_NOTICES)

        def prepare(say: Say) -> StepResult:
            with target.locked(home, tools):
                after = target.prepare(home, say)
            return StepResult("verified", target.summary(after))

        changes.steps.append(Step(target.line(), alias, home, prepare))
        tool_flags = "".join(f" --tool {tool}" for tool in sorted(set(tools)))
        ref_flag = " --ref main" if ref == "main" else ""
        return _apply_account_plan(changes, f"{legion} remote deploy {alias}{tool_flags}{ref_flag}", target.binding(), yes=yes, approval=approval, errors=errors, remote=True)
    except errors as error:
        click.echo(error_line(str(error)), err=True)
        return 1


def _apply_account_plan(changes: Plan, apply_command: str, binding: list[str], *, yes: bool, approval: str | None, errors: tuple[type[Exception], ...], remote: bool = False) -> int:
    lines = [step.line for step in changes.steps]
    fingerprint = hashlib.sha256(json.dumps([apply_command, *binding, *changes.notices, *lines]).encode()).hexdigest()
    if remote:
        return _apply_remote_plan(changes, f"{apply_command} --approval {fingerprint} --yes", yes=yes, changed=approval is not None and approval != fingerprint)
    if changes.steps:
        changes.notices.append(f"Apply with: {apply_command} --approval {fingerprint} --yes")
    if approval is not None and approval != fingerprint:
        click.echo(error_line("The add plan changed. Review the current plan before applying."), err=True)
        for line in [*changes.notices, *lines]:
            click.echo(line)
        return 1
    for step in changes.steps:
        step.needs_yes = True
        step.stop_on_failure = True
    return apply(changes, yes=yes, errors=errors).exit_code


def _apply_remote_plan(changes: Plan, command: str, *, yes: bool, changed: bool) -> int:
    step = next(iter(changes.steps), None)
    if step is None:
        if changes.summary:
            click.echo(changes.summary)
        return 0
    if changed:
        click.echo(error_line(f"The {changes.name} plan changed. Review the current plan before applying."), err=True)
        click.echo("Read-only preview. Nothing changed.")
    if changed or not yes:
        for line in changes.notices:
            click.echo(line)
        if not changed:
            click.echo("Legion will run these steps over SSH if you answer yes.")
        for number, line in enumerate(step.line.splitlines(), 1):
            click.echo(f"{number}. {line}")
        if changed:
            click.echo(f"Apply with: {command}")
            return 1
        if not _approved():
            click.echo("Plan left unapplied. Nothing changed.")
            click.echo(f"Apply with: {command}")
            return 0
    elif changes.name == "add" and _setup.DISPATCH_PAUSE_NOTICE in changes.notices:
        click.echo(_setup.DISPATCH_PAUSE_NOTICE, err=True)
    outcome = step.run(partial(click.echo, err=True))
    if isinstance(outcome, StepResult):
        click.echo(outcome.summary)
    if changes.summary:
        click.echo()
        click.echo(changes.summary)
    return 0


def _provision_container(prerequisites: list[_container.Prerequisite], _say: Say) -> str:
    for prerequisite in prerequisites:
        if prerequisite.owner_only:
            raise SecurityError(prerequisite.hint)
    _container.apply_prerequisites(prerequisites)
    return "verified"


def _fixed_profile_steps(changes: Plan, home: Path, settings: PersonalisationSettings, tool: ToolDescriptor, agent: Agent, source: str | None) -> None:
    if any(row.id == agent.id for row in settings.agents):
        changes.notices.append(f"skip: account {agent.id} (already done)")
        return
    plugin = "the shared plugin" if tool.plugin_from else "the plugin"
    if source:
        raise LifecycleError(f"Add this account without --source. Use legion install to set up {plugin}.")
    if (check := getattr(load_skill(tool.id, "plan.py"), "check_install", None)) and (problem := check()):
        raise LifecycleError(problem)
    if _targets.account_command(home, tool, None) is None:
        if tool.plugin_from:
            raise LifecycleError(f"The shared plugin needs {tool.command}. Run legion tool install --tool {tool.plugin_from}, then add the account again.")
        raise LifecycleError(f"Run legion tool install --tool {tool.id}, then add the account again.")

    def record(_say: Say) -> str:
        _accounts.record_profile(home, agent, None, lambda: None)
        return "created"

    changes.steps.append(Step(f"Record {tool.title} account {agent.id}.", agent.id, home, record))
    changes.notices.append(f"Run legion install for {plugin} before launching this account.")


def _profile_add_steps(changes: Plan, home: Path, settings: PersonalisationSettings, tool: ToolDescriptor, agent: Agent, source: str | None) -> None:
    account = agent.id
    existing = next((row for row in settings.agents if row.id == account), None)
    is_container = resolve_worker(settings, agent.worker).kind == "container"
    folder = _targets.account_folder(home, agent)
    name = container_name(agent.worker)
    container_location = f"in container environment {name}" if name is not None else "in a local container"
    where = container_location if is_container else "on this machine"
    changes.notices.append(f"Add {tool.id.capitalize()} account {account} {where}.")
    file = settings_path(home)
    location = where if file.is_file() else f"{where} in {file}"

    def record_account(before_record: Callable[[], None], _say: Say, *, after_record: Callable[[], None] | None = None) -> str:
        _accounts.record_profile(home, agent, existing, before_record, after_record=after_record)
        return "created" if existing is None else "ready"

    if is_container:
        container_folder(home, agent, settings)
        prerequisites = _container.container_prerequisites()
        _container.check_profile_access(folder)
        if prerequisites:
            changes.steps.append(Step("Verify container prerequisites and apply the listed steps.", "container prerequisites", home, partial(_provision_container, prerequisites)))
            changes.notices.extend(prerequisite.hint for prerequisite in prerequisites)
        profile = account_profile(home, folder, tool, worker=True)
        if existing is None or not folder.is_dir() or (profile is not None and not profile.path.is_file()):
            prefix = f"Record {account} {location}. " if existing is None else ""
            edits, _ = profile.changes("preview") if profile is not None else ([], [])
            action = " and ".join([f"{prefix}Create dedicated account folder {folder}", *edits])

            def check_container() -> None:
                if not prerequisites:
                    # Verify that tools present at preview are still usable before recording the profile.
                    _container.apply_prerequisites(prerequisites)
                _container.check_profile_access(_container.container_profile_folder(home, agent))

            def prepare_container() -> None:
                _container.prepare_container_profile(home, agent)

            changes.steps.append(Step(action, account, folder, partial(record_account, check_container, after_record=prepare_container)))
    else:
        origin = _plugins.Source.resolve(source or DEFAULT_SOURCE, "release", source is not None)
        catalog = load_catalog(origin.checkout or origin.location, origin.ref)
        entry = catalog_tool(catalog, tool.id)
        if _targets.is_default_folder(home, entry, folder) or any(
            other.id != account and resolve_worker(settings, other.worker).kind != "ssh" and same_path(resolve_directory(folder), resolve_directory(_targets.account_folder(home, other)))
            for other in settings.agents
        ):
            raise LifecycleError(f"account {account} shares {folder}; choose an account with a dedicated folder.")
        prepare = None
        if existing is None or not folder.is_dir():

            def prepare_local() -> None:
                _launchers.target(agent, tool, home, registered=existing is not None)
                folder.mkdir(parents=True, exist_ok=True)

            action = f"Create account folder {folder}" + (f" and record {account} {location}" if existing is None else "") + "."
            prepare = Step(action, account, folder, partial(record_account, prepare_local))
        changes.steps.extend(_profile_steps(home, agent, entry, origin, [], needs_plugin=_profile_plugin_copy(home, agent, entry, origin) is None, prepare=prepare))
        _knowledge_steps(changes, home, catalog.tools, settings, [agent], catalog.wiki, settings.knowledge_enabled, include_hub=False)

    if not changes.steps:
        changes.notices.append(f"skip: account {account} (already done)")
    else:
        first = changes.steps[0]
        run = first.run

        def recheck(say: Say) -> str | StepResult:
            _accounts.check_profile(home, agent, existing)
            return run(say)

        first.run = recheck


def _notes_step(changes: Plan, home: Path) -> None:
    file = settings_path(home)
    notes = file.with_name("notes.md")
    if not notes.is_file():
        changes.steps.append(Step(f"Create notes in {notes}", "notes", file.parent, partial(_initialize_notes, home, notes), needs_yes=False))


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


def _install_cli(home: Path, entry: CatalogTool, say: Say) -> str:
    installer = _tool_install.ToolInstaller(home, _tool_install.current_platform(), True, say)
    if installer.install(entry.id) != 0:
        raise LifecycleError(f"{entry.id} install failed")
    _add_saved_folders()
    if _targets.account_command(home, entry, None) is None:
        raise LifecycleError(f"{entry.id} is still missing from PATH. Open a new terminal, then run legion install again")
    return "available"


def _cli_step(home: Path, entry: CatalogTool, *, show_result: bool = True) -> Step:
    hints = ", ".join(_tool_install.install_hints(entry.id, _tool_install.current_platform()))
    return Step(f"Install {entry.id} ({hints})", entry.id, home, partial(_install_cli, home, entry), show_result=show_result)


def _home_steps(changes: Plan, home: Path) -> None:
    file = settings_path(home)
    if not file.is_file():
        changes.steps.append(Step(f"Create settings in {file}", "settings", file.parent, partial(_initialize_settings, home), stop_on_failure=True))
    else:
        changes.notices.append("skip: settings (already done)")
    if file.with_name("notes.md").is_file():
        changes.notices.append("skip: notes (already done)")
    _notes_step(changes, home)


def _install_target(
    home: Path,
    entry: CatalogTool,
    folder: Path,
    profile: Profile | None,
    source: _plugins.Source,
    roots: list[Copy],
    say: Say,
    *,
    prepared: _plugins.Installation | None = None,
) -> str:
    command = _targets.account_command(home, entry, None)
    if command is None:
        raise LifecycleError(f"{entry.id} command is missing; install it or repair the configured command.")
    if profile:
        _, notices = profile.changes("apply")
        for notice in notices:
            say(f"skip: {notice} (already done)")
    if prepared is not None and not prepared.commands:
        return "ready"
    return _install_plugin(entry.model_copy(update={"command": command}), folder, source, roots, say, prepared=prepared)


def _profile_plugin_copy(home: Path, agent: Agent, entry: CatalogTool, source: _plugins.Source) -> Copy | None:
    command = _targets.account_command(home, entry, agent.command)
    if command is None:
        return None
    try:
        return _plugins.registered_copy(entry.model_copy(update={"command": command}), _targets.account_folder(home, agent), source=source)
    except ERRORS:
        return None  # The account step reports the listing failure during apply.


def _profile_steps(
    home: Path,
    agent: Agent,
    entry: CatalogTool,
    source: _plugins.Source,
    roots: list[Copy],
    *,
    needs_plugin: bool,
    prepare: Step | None = None,
) -> list[Step]:
    folder = _targets.account_folder(home, agent)
    command = _targets.account_command(home, entry, agent.command)
    steps: list[Step] = []
    if command is None and agent.command is None:
        steps.append(_cli_step(home, entry, show_result=False))
    if prepare is not None:
        steps.append(prepare)
    tool = _accounts.get_tool(agent.tool)
    profile = account_profile(home, folder, tool)
    actions = [f"Install legion for {entry.id} in {folder}"] if needs_plugin else []
    if profile is not None:
        pending, _ = profile.changes("preview")
        actions.extend(pending)
    if actions:
        action = partial(_setup_account, home, agent, entry, profile, source, roots, needs_plugin)
        steps.append(Step(" and ".join(actions), agent.id, folder, action))
    return steps


def _setup_account(
    home: Path,
    agent: Agent,
    entry: CatalogTool,
    profile: Profile | None,
    source: _plugins.Source,
    roots: list[Copy],
    needs_plugin: bool,
    say: Say,
) -> str:
    folder = _targets.account_folder(home, agent)
    command = _targets.account_command(home, entry, agent.command)
    if command is None:
        raise LifecycleError(f"{entry.id} command is missing; install it or repair the configured command.")
    if profile is not None:
        _, notices = profile.changes("apply")
        for notice in notices:
            say(f"skip: {notice} (already done)")
    entry = entry.model_copy(update={"command": command})
    copy = _plugins.registered_copy(entry, folder, source=source)
    if copy:
        roots.append(copy)
        say(f"skip: legion in {folder} (already done)")
        return "already done"
    if not needs_plugin:
        raise LifecycleError(f"Legion in {folder} changed; preview the command again.")
    return _install_plugin(entry, folder, source, roots, say)


def _set_knowledge(home: Path, choice: bool, say: Say) -> str:
    with _settings_io.writer(home, require_existing=False):
        settings = _settings_io.load_or_empty(home)
        if settings.knowledge_enabled == choice:
            say(f"skip: knowledge {'enabled' if choice else 'off'} (already done)")
            return "already done"
        settings.knowledge_enabled = choice
        _settings_io.save_locked(home, settings)
    return "enabled" if choice else "off"


def _with_knowledge(home: Path, run: Callable[[], str], say: Say) -> str:
    with _settings_io.writer(home, require_existing=False):
        if not _settings_io.load_or_empty(home).knowledge_enabled:
            say("skip: knowledge (off)")
            return "off"
        return run()


def _wiki_removal_error(error: Exception) -> LifecycleError:
    return LifecycleError(f"{str(error).rstrip('. ')}. Fix or remove this account, then run legion install --no-knowledge again.")


def _remove_wiki(home: Path, entry: CatalogTool, folder: Path, arguments: list[list[str]], say: Say) -> str:
    try:
        return _with_knowledge(home, partial(_remove_from, entry, folder, arguments, False, say), say)
    except ERRORS as error:
        raise _wiki_removal_error(error) from None


def _initialize_hub(home: Path, updating: bool, say: Say) -> str:
    def initialize() -> str:
        lines: list[str] = []
        try:
            return "ready" if _knowledge_hub.initialize(home, lines) else "already done"
        except _knowledge_hub.KnowledgeGitError as error:
            if not updating:
                raise
            raise LifecycleError(f"git {error.operation} exited with code {error.exit_code}. Check Git in the knowledge hub, then run legion update again") from None
        finally:
            for line in lines:
                say(line)

    return _with_knowledge(home, initialize, say)


def _knowledge_steps(
    changes: Plan,
    home: Path,
    entries: list[CatalogTool],
    settings: PersonalisationSettings,
    agents: list[Agent],
    pin: PluginPin | None,
    enabled: bool | None,
    *,
    include_hub: bool = True,
) -> None:
    if not enabled or pin is None:
        return

    updating = changes.name == "update"
    if include_hub:
        folder = home / ".legion/knowledge"
        if updating:
            click.echo("Checking the knowledge hub...", err=True)
        if _knowledge_hub.needs_initialization(home):
            action = partial(_initialize_hub, home, updating)
            changes.steps.append(Step(f"Prepare the knowledge hub in {folder}", "knowledge hub", folder, action, needs_yes=updating, progress="Preparing the knowledge hub...", loads_skills=False))
        elif not updating:
            changes.notices.append("skip: knowledge hub (already done)")

    by_tool = {entry.id: entry for entry in entries}
    seen: set[tuple[str, str]] = set()
    for agent in (agent for agent in agents if placement(agent) == "local"):
        entry = by_tool.get(agent.tool)
        if entry is None:
            if updating:
                target = f"{agent.id} knowledge"
                reason = f"The selected catalog does not list {agent.tool}."
                click.echo(f"{target} check failed. {reason}", err=True)
                changes.failures.append(Failure(target, reason))
            continue
        folder = _targets.account_folder(home, agent)
        key = agent.tool, _targets.folder_key(folder)
        if key not in seen and not _targets.is_default_folder(home, entry, folder):
            seen.add(key)
            update_target = _plugins.UpdateTarget(_update_target(home, entry, folder, settings).tool, f"{agent.id} knowledge in {folder}", partial(click.echo, err=True)) if updating else None
            prepared = None
            if update_target:
                prepared = _plan_wiki_update(changes, home, agent, entry, folder, pin, update_target)
                if prepared is None or not prepared.commands:
                    continue
            elif not _plan_install_wiki(changes, home, agent, entry, folder, pin):
                continue
            action = partial(_install_wiki, home, agent, entry, folder, pin, target=update_target, prepared=prepared)
            line = f"Ensure llm-wiki for {agent.id} in {folder}"
            changes.steps.append(Step(line, f"{agent.id} knowledge", folder, action, progress=f"Installing llm-wiki for {agent.id} in {folder}..."))


def _plan_install_wiki(changes: Plan, home: Path, agent: Agent, entry: CatalogTool, folder: Path, pin: PluginPin) -> bool:
    if any(failure.target == agent.tool and failure.folder is not None and same_path(failure.folder, folder) for failure in changes.failures):
        return False
    command = _targets.account_command(home, entry, agent.command)
    if command is None:
        return True
    try:
        prepared = _plugins.installation_steps(entry.model_copy(update={"command": command}), folder, _plugins.Source(pin.source, pin.tag), pin=pin)
    except ERRORS as error:
        if changes.name != "install":
            raise
        changes.failures.append(Failure(f"{agent.id} knowledge", " ".join(str(error).split()), folder))
        return False
    if not prepared.commands and changes.name == "install":
        changes.notices.append(f"skip: {pin.plugin_id} in {folder} (already done)")
    return bool(prepared.commands)


def _install_wiki(
    home: Path,
    agent: Agent,
    entry: CatalogTool,
    folder: Path,
    pin: PluginPin,
    say: Say,
    *,
    target: _plugins.UpdateTarget | None,
    prepared: _plugins.Installation | None,
) -> str:
    def ensure() -> str:
        command = _targets.account_command(home, entry, agent.command)
        if command is None:
            raise LifecycleError(f"{entry.id} command is missing")
        tool = entry.model_copy(update={"command": command})
        return _plugins.install(tool, folder, _plugins.Source(pin.source, pin.tag), False, say, pin=pin, target=target, prepared=prepared)[1]

    return _with_knowledge(home, ensure, say)


def _plan_wiki_update(changes: Plan, home: Path, agent: Agent, entry: CatalogTool, folder: Path, pin: PluginPin, target: _plugins.UpdateTarget) -> _plugins.Installation | None:
    try:
        command = _targets.account_command(home, entry, agent.command)
        if command is None:
            raise LifecycleError("the tool command is missing. Check this account's command and retry")
        tool = entry.model_copy(update={"command": command})
        return _plugins.installation_steps(tool, folder, _plugins.Source(pin.source, pin.tag), pin=pin, target=target)
    except _run.CommandTimeoutError:
        raise
    except ERRORS as error:
        _failed_check(changes, target, error)
        return None


def _version_path(home: Path) -> Path:
    stamp = home / ".legion/version"
    if not owner_path_safe(stamp, home):
        raise LifecycleError(f"version stamp path contains a link: {stamp}")
    return stamp


def _version_recorded(home: Path, version: str) -> bool:
    stamp = _version_path(home)
    return stamp.is_file() and stamp.read_text(encoding="utf-8").strip() == version


def _write_version(home: Path, version: str) -> None:
    _generated.write_generated(_version_path(home), version + "\n", executable=False)


def finish_install(home: Path) -> None:
    uv = _uv_tool.find_uv()
    version = _uv_tool.installed_version(uv) if uv else None
    if version is not None and not _version_recorded(home, version):
        _write_version(home, version)


def _stderr(line: str) -> None:
    click.echo(line, err=True)


def first_run(home: Path, *, report_settings_errors: bool = True) -> None:
    stamp = home / ".legion/version"
    if not settings_path(home).is_file() or (not run_folder(home).is_dir() and not stamp.exists()):
        return
    try:
        version = _uv_tool.plugin_version(PLUGIN_ROOT)
        if _version_recorded(home, version):
            return
        with saved_path():
            changes = plan(home, "install", finishing=True)
            pending = [step for step in changes.steps if step.needs_yes]
            safe = Plan("finish", [step for step in changes.steps if not step.needs_yes])
            if safe.steps:
                approve_plan(safe, yes=True, say=_stderr)
                failures = apply_steps(safe, errors=INSTALL_ERRORS, say=_stderr).failures
                for failure in failures:
                    click.echo(f"First-run check: {failure.location}: {failure.reason}", err=True)
                if failures:
                    return
            for failure in changes.failures:
                click.echo(f"First-run check: {failure.location}: {failure.reason}", err=True)
            if pending:
                if not safe.steps:
                    click.echo("Finish plan:", err=True)
                    for step in pending:
                        click.echo(f"  {step.line}", err=True)
                click.echo(NEEDS_INSTALL, err=True)
            _write_version(home, version)
    except _settings_io.OldChannelRowsError:
        return
    except INSTALL_ERRORS as error:
        settings_error = isinstance(error, _settings_io.SettingsError) or isinstance(error.__cause__, _settings_io.SettingsError)
        if report_settings_errors or not settings_error:
            click.echo(f"First-run check: {' '.join(str(error).split())}", err=True)
