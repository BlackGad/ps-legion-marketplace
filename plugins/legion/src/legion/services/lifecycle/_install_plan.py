# Plan an install or an update of the home, the plugin in each account folder and the Legion command.

import sys
from functools import partial
from pathlib import Path
from typing import Literal

import click

from legion.core import _run, _settings_io, _stop_event
from legion.core._apply import (
    Failure,
    Plan,
    Say,
    Step,
)
from legion.core._home import full_path, settings_path
from legion.core._plugin import DEFAULT_SOURCE
from legion.core._settings_models import (
    CatalogTool,
    PersonalisationSettings,
    ToolsCatalog,
    placement,
)
from legion.core._validate import load_tool_descriptor, validation_descriptors
from legion.services.accounts import _accounts
from legion.services.accounts._profile import Profile, account_profile
from legion.services.installation import _tool_install, _uv_tool
from legion.services.lifecycle import _plugins, _targets
from legion.services.lifecycle._catalog import load_catalog
from legion.services.lifecycle._cli_step import cli_step
from legion.services.lifecycle._errors import ERRORS, INSTALL_ERRORS, LifecycleError
from legion.services.lifecycle._home_files import add_home_steps
from legion.services.lifecycle._knowledge import KnowledgePlanner
from legion.services.lifecycle._legion_command import LegionCommandPlanner
from legion.services.lifecycle._post_update import check_post_update

Intent = Literal["install", "update"]
MEMBERS_KEEP_PLUGIN = "Running members keep their current plugin until they exit. Let them finish before updating."


def plan(
    home: Path,
    intent: Intent,
    *,
    source: str | Path = DEFAULT_SOURCE,
    source_explicit: bool = False,
    ref: str = "release",
    dry_run: bool = False,
    knowledge: bool | None = None,
    yes: bool = False,
    finishing: bool = False,
) -> Plan:
    updating = intent == "update"
    if updating:
        click.echo("Checking the update source...", err=True)
    home = full_path(home)
    _uv_tool.check_home_path(home)
    if not updating and validation_descriptors() is None:
        raise LifecycleError(_uv_tool.descriptor_recovery())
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
        add_home_steps(changes, home, yes=yes)
    command_planner = LegionCommandPlanner(changes, home, origin, finishing=finishing)
    planner = InstallPlanner(changes, home, settings, catalog, origin, command_planner, finishing=finishing)
    planner.add_steps(knowledge)
    if planner.post_sources and (notice := check_post_update(home, planner.post_sources)):
        changes.notices.append(notice)
    if updating:
        if not any(step.needs_yes for step in changes.steps):
            changes.steps.clear()
        else:
            if command_planner.replaces_command:
                for warning in _uv_tool.dispatch_stop_warnings(home):
                    click.echo(warning, err=True)
            if _stop_event.running_members(home):
                click.echo(MEMBERS_KEEP_PLUGIN, err=True)
    elif not (changes.steps or changes.failures):
        changes.summary = "Nothing to do. Legion is already installed for the available targets."
    return changes


def _load_settings(home: Path, *, references: bool) -> PersonalisationSettings:
    try:
        return _settings_io.load_or_empty(home, references=references)
    except _settings_io.SettingsError as error:
        raise LifecycleError(f"Fix invalid settings in {settings_path(home)}: {str(error).rstrip('.')}. Run legion status for settings checks.") from error


def _source_label(source: _plugins.Source) -> str:
    if source.checkout:
        return str(source.checkout)
    if source.location == DEFAULT_SOURCE and source.ref == "release" and not source.explicit:
        return f"{source.location} (stable for new registrations; existing targets use their registered marketplace)"
    return f"{source.location} ({'main' if source.ref == 'main' else 'stable'})"


class InstallPlanner:
    def __init__(self, changes: Plan, home: Path, settings: PersonalisationSettings, catalog: ToolsCatalog, source: _plugins.Source, command: LegionCommandPlanner, *, finishing: bool) -> None:
        self._changes = changes
        self._home = home
        self._settings = settings
        self._catalog = catalog
        self._source = source
        self._command = command
        self._finishing = finishing
        self.post_sources: list[Path | _targets.MarketplaceOrigin] = []

    def add_steps(self, knowledge: bool | None) -> None:
        changes, home, settings = self._changes, self._home, self._settings
        updating = changes.name == "update"
        plugins_may_change = False
        has_targets = False
        skipped: list[str] = []
        knowledge_agents = settings.agents
        for entry in self._catalog.tools:
            account_folders: dict[str, bool] = {}
            if not updating:
                for agent in settings.agents:
                    if agent.tool == entry.id and placement(agent) == "local":
                        key = _targets.folder_key(_targets.account_folder(home, agent))
                        account_folders[key] = account_folders.get(key, False) or agent.command is None
            folders = _targets.folders(home, entry, settings, include_stock=not self._finishing)
            show_probe = updating or any(item.command and _targets.installed_version(item.path, entry) is None for item in folders)
            problem = None if self._finishing else _targets.stock_problem(entry, partial(click.echo, err=True) if show_probe else None)
            stock_command = _targets.account_command(home, entry, None)
            if problem:
                changes.rejected_tools.add(entry.id)
                skipped.extend(filter(None, (f"skip: {entry.id} ({problem})", _install_hint(entry))))
                knowledge_agents = [agent for agent in knowledge_agents if agent.tool != entry.id or agent.command is not None]
                folders = _targets.folders(home, entry, settings, include_stock=False)
            offered_folders: set[str] = set()
            if not problem and any(account_folders.values()) and stock_command is None:
                offered_folders = {key for key, uses_stock in account_folders.items() if uses_stock}
                changes.steps.append(cli_step(home, entry))
                stock = _targets.default_folder(home, entry)
                if not self._finishing and stock is not None and _targets.folder_key(stock) not in account_folders:
                    folders.insert(0, _targets.ToolFolder(stock, None))
                    offered_folders.add(_targets.folder_key(stock))
            elif not problem and not updating and not any(item.command for item in folders):
                changes.notices.extend(filter(None, (f"skip: {entry.id} (not installed)", _install_hint(entry))))
            has_targets |= bool(folders)
            for item in folders:
                folder, command = item.path, item.command
                key = _targets.folder_key(folder)
                target = _targets.UpdateTarget.for_folder(home, entry, folder, settings) if updating else None
                reason = problem if command == stock_command else None
                if command is None and key not in offered_folders:
                    retry = ". Check this account's command and retry" if updating else ". Check the configured command"
                    reason = f"{entry.id} command is missing{retry}"
                if reason:
                    if target:
                        target.record_failure(changes, LifecycleError(reason))
                    else:
                        changes.failures.append(Failure(entry.id, reason, folder))
                    continue
                tool = entry.model_copy(update={"command": command}) if command else entry
                if target:
                    changed = self._add_update(tool, folder, target)
                else:
                    profile = account_profile(home, folder, _accounts.get_tool(entry.id)) if key in account_folders else None
                    changed = self._add_install(tool, folder, profile, pending_cli=command is None)
                plugins_may_change |= changed
        enabled = settings.knowledge_enabled if knowledge is None else knowledge
        knowledge_planner = KnowledgePlanner(changes, home, settings, self._catalog)
        if not updating and knowledge is not None:
            knowledge_planner.add_choice(knowledge)
        knowledge_planner.add_steps(knowledge_agents, enabled)
        command_sources = self._command.add_steps(fallback=not has_targets and not changes.failures, plugins_may_change=plugins_may_change)
        self.post_sources.extend(command_sources)
        # Keep failed version checks visible even when the command is already current.
        changes.notices.extend(skipped)

    def _add_install(self, tool: CatalogTool, folder: Path, profile: Profile | None, *, pending_cli: bool) -> bool:
        changes = self._changes
        try:
            edits, notices = profile.changes("check") if profile else ([], [])
            prepared = None if pending_cli else _plugins.installation_steps(tool, folder, self._source)
        except _run.CommandTimeoutError:
            raise
        except INSTALL_ERRORS as error:
            changes.failures.append(Failure(tool.id, " ".join(str(error).split()), folder))
            return False

        needs_plugin = prepared is None or bool(prepared.commands)
        if prepared and (before := prepared.existing_copy):
            self._command.record_found(before)
            if not needs_plugin:
                self._command.record_installed(before)
                changes.current_targets.add(tool.id)
                changes.notices.append(f"skip: legion {before.version} in {folder} (already done)")
        if not (needs_plugin or edits):
            changes.notices.extend(f"skip: {notice} (already done)" for notice in notices)
            return False

        actions = edits
        if needs_plugin:
            if prepared and prepared.destination is not None:
                self.post_sources.append(prepared.destination)
            version = _targets.installed_version(folder, tool)
            actions = [f"Install legion for {tool.id} in {folder} ({version or 'not installed'})", *edits]
        action = partial(self._install_target, tool, folder, profile, prepared=prepared)
        changes.steps.append(Step(" and ".join(actions), tool.id, folder, action))
        return needs_plugin

    def _add_update(self, tool: CatalogTool, folder: Path, target: _targets.UpdateTarget) -> bool:
        try:
            prepared = _plugins.installation_steps(tool, folder, self._source, updating=True, target=target)
        except _run.CommandTimeoutError:
            raise
        except ERRORS as error:
            target.record_failure(self._changes, error)
            return False
        before = prepared.existing_copy
        if before:
            self._command.record_found(before)
        needs_plugin = bool(prepared.commands)
        if needs_plugin and prepared.destination is not None:
            self.post_sources.append(prepared.destination)
        line = f"{'Update' if before else 'Install'} the {target.tool} plugin for {target.name}."
        progress = f"{'Updating' if before else 'Installing'} the {target.tool} plugin for {target.name}..." if needs_plugin else None
        action = partial(self._install_plugin, tool, folder, updating=True, prepared=prepared, target=target)
        self._changes.steps.append(Step(line, target.label, folder, action, needs_yes=needs_plugin, progress=progress))
        return needs_plugin

    def _install_target(self, entry: CatalogTool, folder: Path, profile: Profile | None, say: Say, *, prepared: _plugins.Installation | None) -> str:
        command = _targets.account_command(self._home, entry, None)
        if command is None:
            raise LifecycleError(f"{entry.id} command is missing; install it or repair the configured command.")
        if profile:
            _, notices = profile.changes("apply")
            for notice in notices:
                say(f"skip: {notice} (already done)")
        if prepared is not None and not prepared.commands:
            return "ready"
        return self._install_plugin(entry.model_copy(update={"command": command}), folder, say, prepared=prepared)

    def _install_plugin(
        self,
        entry: CatalogTool,
        folder: Path,
        say: Say,
        *,
        updating: bool = False,
        prepared: _plugins.Installation | None = None,
        target: _targets.UpdateTarget | None = None,
    ) -> str:
        result = _plugins.install(entry, folder, self._source, say, updating=updating, prepared=prepared, target=target)
        if result.copy:
            self._command.record_installed(result.copy)
        return result.summary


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
