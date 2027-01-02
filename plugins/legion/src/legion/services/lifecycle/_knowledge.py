# Plan the knowledge choice, the knowledge hub and llm-wiki in the accounts.

from collections.abc import Callable
from functools import partial
from pathlib import Path

import click

from legion.core import _run, _settings_io
from legion.core._apply import (
    Failure,
    Plan,
    Say,
    Step,
    raise_error,
)
from legion.core._home import same_path, settings_path
from legion.core._settings_models import (
    Agent,
    CatalogTool,
    PersonalisationSettings,
    PluginPin,
    ToolsCatalog,
    placement,
)
from legion.core._skill_limits import tool_label
from legion.core._validate import load_tool_descriptor
from legion.services.installation import _knowledge_hub
from legion.services.lifecycle import _plugins, _targets
from legion.services.lifecycle._errors import ERRORS, LifecycleError


class KnowledgePlanner:
    def __init__(self, changes: Plan, home: Path, settings: PersonalisationSettings, catalog: ToolsCatalog) -> None:
        self._changes = changes
        self._home = home
        self._settings = settings
        self._catalog = catalog

    def add_choice(self, choice: bool) -> None:
        if choice == self._settings.knowledge_enabled:
            self._changes.notices.append(f"skip: knowledge {'enabled' if choice else 'off'} (already done)")
            return
        if not choice:
            self._add_removals()
        line = f"Turn knowledge {'on' if choice else 'off'}"
        self._changes.steps.append(Step(line, "knowledge", settings_path(self._home).parent, partial(self._set_knowledge, choice)))

    def add_steps(self, agents: list[Agent], enabled: bool | None, *, include_hub: bool = True) -> None:
        pin = self._catalog.wiki
        if not enabled or pin is None:
            return

        updating = self._changes.name == "update"
        if include_hub:
            self._add_hub(updating)

        by_tool = {entry.id: entry for entry in self._catalog.tools}
        seen: set[tuple[str, str]] = set()
        for agent in (agent for agent in agents if placement(agent) == "local"):
            entry = by_tool.get(agent.tool)
            if entry is None:
                if updating and ((tool := load_tool_descriptor(agent.tool)) is None or tool.plugin is not None):
                    target = f"{agent.id} knowledge"
                    reason = f"The selected catalog does not list {agent.tool}."
                    click.echo(f"{target} check failed. {reason}", err=True)
                    self._changes.failures.append(Failure(target, reason))
                continue
            folder = _targets.account_folder(self._home, agent)
            key = agent.tool, _targets.folder_key(folder)
            if key not in seen and not _targets.is_default_folder(self._home, entry, folder):
                seen.add(key)
                update_target = None
                if updating:
                    update_target = _targets.UpdateTarget(tool_label(entry.id), f"{agent.id} knowledge in {folder}", partial(click.echo, err=True))
                prepared = None
                if update_target:
                    prepared = self._check_update(agent, entry, folder, pin, update_target)
                    if prepared is None or not prepared.commands:
                        continue
                elif not self._needs_install(agent, entry, folder, pin):
                    continue
                action = partial(self._with_knowledge, partial(self._ensure_wiki, agent, entry, folder, pin, update_target, prepared))
                line = f"Ensure llm-wiki for {agent.id} in {folder}"
                self._changes.steps.append(Step(line, f"{agent.id} knowledge", folder, action, progress=f"Installing llm-wiki for {agent.id} in {folder}..."))

    def _add_hub(self, updating: bool) -> None:
        folder = self._home / ".legion/knowledge"
        if updating:
            click.echo("Checking the knowledge hub...", err=True)
        damaged_registry = _knowledge_hub.registry_status(self._home) == "damaged"
        if updating and damaged_registry:
            next_step = "Open Status and choose Repair." if _knowledge_hub.can_prepare_hub(self._home) else "Open Status for details."
            self._changes.notices.append(f"The knowledge wiki list is damaged. {next_step}")
        if _knowledge_hub.needs_initialization(self._home, repair_registry=not updating):
            repair_registry = not updating and damaged_registry
            action = partial(self._with_knowledge, partial(self._write_hub, updating, repair_registry))
            line = f"Prepare the knowledge hub in {folder}"
            if repair_registry:
                line += "\n  The wiki list will be given up and backed up. The wiki folders will stay."
            self._changes.steps.append(Step(line, "knowledge hub", folder, action, needs_yes=updating or repair_registry, progress="Preparing the knowledge hub...", loads_skills=False))
        elif not updating:
            self._changes.notices.append("skip: knowledge hub (already done)")

    def _add_removals(self) -> None:
        pin = self._catalog.wiki
        if pin is None:
            return
        for removal in _targets.removal_targets(self._home, self._catalog, self._settings):
            if (account := removal.wiki_account) is None:
                continue
            folder = removal.folder
            if removal.command is None:
                self._changes.notices.append(f"skip: {account} knowledge in {folder} (no command for this folder)")
                continue
            target = removal.tool.model_copy(update={"command": removal.command})
            line = f"Remove llm-wiki for {account} in {folder}"
            action: Callable[[Say], str]
            try:
                arguments = _plugins.removal_steps(target, folder, pin)
            except ERRORS as error:
                action = partial(raise_error, _wiki_removal_error(error))
            else:
                if not arguments:
                    self._changes.notices.append(f"skip: llm-wiki for {account} in {folder} (already done)")
                    continue
                line += "\n  " + "\n  ".join(_plugins.command_line(target, args, folder) for args in arguments)
                action = partial(self._remove_wiki, target, folder, arguments)
            self._changes.steps.append(Step(line, f"{account} knowledge", folder, action, stop_on_failure=True, progress=f"Removing llm-wiki for {account} in {folder}..."))

    def _needs_install(self, agent: Agent, entry: CatalogTool, folder: Path, pin: PluginPin) -> bool:
        if any(failure.target == agent.tool and failure.folder is not None and same_path(failure.folder, folder) for failure in self._changes.failures):
            return False
        command = _targets.account_command(self._home, entry, agent.command)
        if command is None:
            return True
        try:
            prepared = _plugins.installation_steps(entry.model_copy(update={"command": command}), folder, _plugins.Source(pin.source, pin.tag), pin=pin)
        except ERRORS as error:
            if self._changes.name != "install":
                raise
            self._changes.failures.append(Failure(f"{agent.id} knowledge", " ".join(str(error).split()), folder))
            return False
        if not prepared.commands and self._changes.name == "install":
            self._changes.notices.append(f"skip: {pin.plugin_id} in {folder} (already done)")
        return bool(prepared.commands)

    def _check_update(self, agent: Agent, entry: CatalogTool, folder: Path, pin: PluginPin, target: _targets.UpdateTarget) -> _plugins.Installation | None:
        try:
            command = _targets.account_command(self._home, entry, agent.command)
            if command is None:
                raise LifecycleError("the tool command is missing. Check this account's command and retry")
            tool = entry.model_copy(update={"command": command})
            return _plugins.installation_steps(tool, folder, _plugins.Source(pin.source, pin.tag), pin=pin, target=target)
        except _run.CommandTimeoutError:
            raise
        except ERRORS as error:
            target.record_failure(self._changes, error)
            return None

    def _set_knowledge(self, choice: bool, say: Say) -> str:
        with _settings_io.writer(self._home, require_existing=False):
            settings = _settings_io.load_or_empty(self._home)
            if settings.knowledge_enabled == choice:
                say(f"skip: knowledge {'enabled' if choice else 'off'} (already done)")
                return "already done"
            settings.knowledge_enabled = choice
            _settings_io.save_locked(self._home, settings)
        return "enabled" if choice else "off"

    def _with_knowledge(self, run: Callable[[Say], str], say: Say) -> str:
        with _settings_io.writer(self._home, require_existing=False):
            if not _settings_io.load_or_empty(self._home, references=self._changes.name == "update").knowledge_enabled:
                say("skip: knowledge (off)")
                return "off"
            return run(say)

    def _remove_wiki(self, entry: CatalogTool, folder: Path, arguments: list[list[str]], say: Say) -> str:
        try:
            return self._with_knowledge(partial(_plugins.remove, entry, folder, arguments, False), say)
        except ERRORS as error:
            raise _wiki_removal_error(error) from None

    def _write_hub(self, updating: bool, repair_registry: bool, say: Say) -> str:
        lines: list[str] = []
        try:
            return "ready" if _knowledge_hub.initialize(self._home, lines, repair_registry=repair_registry) else "already done"
        except _knowledge_hub.KnowledgeGitError as error:
            if not updating:
                raise
            raise LifecycleError(f"git {error.operation} exited with code {error.exit_code}. Check Git in the knowledge hub, then run legion update again") from None
        finally:
            for line in lines:
                say(line)

    def _ensure_wiki(self, agent: Agent, entry: CatalogTool, folder: Path, pin: PluginPin, target: _targets.UpdateTarget | None, prepared: _plugins.Installation | None, say: Say) -> str:
        command = _targets.account_command(self._home, entry, agent.command)
        if command is None:
            raise LifecycleError(f"{entry.id} command is missing")
        tool = entry.model_copy(update={"command": command})
        return _plugins.install(tool, folder, _plugins.Source(pin.source, pin.tag), say, pin=pin, target=target, prepared=prepared).summary


def _wiki_removal_error(error: Exception) -> LifecycleError:
    return LifecycleError(f"{str(error).rstrip('. ')}. Fix or remove this account, then run legion install --no-knowledge again.")
