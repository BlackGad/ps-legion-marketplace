# Plan the folder, record and plugins of a local or container account.

from collections.abc import Callable
from functools import partial
from pathlib import Path

from legion.core._apply import (
    Plan,
    Say,
    Step,
    StepResult,
)
from legion.core._home import resolve_directory, same_path, settings_path
from legion.core._plugin import DEFAULT_SOURCE
from legion.core._settings_models import (
    Agent,
    CatalogTool,
    PersonalisationSettings,
    ToolDescriptor,
    container_name,
    resolve_worker,
)
from legion.services.accounts import _accounts, _launchers
from legion.services.accounts._profile import Profile, account_profile
from legion.services.dispatch._security import SecurityError, container_folder
from legion.services.lifecycle import _plugins, _targets
from legion.services.lifecycle._catalog import catalog_tool, load_catalog
from legion.services.lifecycle._cli_step import can_offer_install, cli_step
from legion.services.lifecycle._errors import ERRORS, LifecycleError
from legion.services.lifecycle._knowledge import KnowledgePlanner
from legion.services.workers import _container


class AccountProfilePlanner:
    def __init__(self, changes: Plan, home: Path, settings: PersonalisationSettings, tool: ToolDescriptor, agent: Agent) -> None:
        self._changes = changes
        self._home = home
        self._settings = settings
        self._tool = tool
        self._agent = agent
        self._existing = next((row for row in settings.agents if row.id == agent.id), None)
        self._folder = _targets.account_folder(home, agent)

    def add_steps(self, source: str | None) -> None:
        changes, home, agent = self._changes, self._home, self._agent
        is_container = resolve_worker(self._settings, agent.worker).kind == "container"
        name = container_name(agent.worker)
        container_location = f"in container environment {name}" if name is not None else "in a local container"
        where = container_location if is_container else "on this machine"
        label = self._tool.title if self._tool.plugin is None else self._tool.id.capitalize()
        changes.notices.append(f"Add {label} account {agent.id} {where}.")
        file = settings_path(home)
        location = where if file.is_file() else f"{where} in {file}"

        if is_container:
            self._add_container_steps(location)
        else:
            self._add_local_steps(source, location)

        if not changes.steps:
            changes.notices.append(f"skip: account {agent.id} (already done)")
        else:
            first = changes.steps[0]
            first.run = partial(self._recheck, first.run)

    def _add_container_steps(self, location: str) -> None:
        changes, home, agent, folder, existing = self._changes, self._home, self._agent, self._folder, self._existing
        container_folder(home, agent, self._settings)
        prerequisites = _container.container_prerequisites()
        _container.check_profile_access(folder)
        if prerequisites:
            changes.steps.append(Step("Verify container prerequisites and apply the listed steps.", "container prerequisites", home, partial(_provision_container, prerequisites)))
            changes.notices.extend(prerequisite.hint for prerequisite in prerequisites)
        profile = account_profile(home, folder, self._tool, worker=True)
        if existing is None or not folder.is_dir() or (profile is not None and not profile.path.is_file()):
            prefix = f"Record {agent.id} {location}. " if existing is None else ""
            edits, _ = profile.changes("preview") if profile is not None else ([], [])
            action = " and ".join([f"{prefix}Create dedicated account folder {folder}", *edits])
            run = partial(self._record_account, partial(self._check_container, prerequisites), after_record=self._prepare_container)
            changes.steps.append(Step(action, agent.id, folder, run))

    def _add_local_steps(self, source: str | None, location: str) -> None:
        home, agent, folder, existing, settings = self._home, self._agent, self._folder, self._existing, self._settings
        record = partial(self._record_account, self._prepare_local)
        if self._tool.plugin is None:
            if agent.command is None and _launchers.stock_command(self._tool) is None and can_offer_install(self._tool):
                self._changes.steps.append(cli_step(home, self._tool))
            else:
                _launchers.target(agent, self._tool, home)
        if not self._tool.has_profile_folder:
            if existing is None:
                self._changes.notices.append(
                    f"Tasks run in your own {self._tool.title} setup, with the MCP servers, plugins and settings you added there. With Full access they run without asking you."
                )
                self._changes.steps.append(Step(f"Record {agent.id} {location}.", agent.id, folder, record))
            return

        prepare = None
        if existing is None or not folder.is_dir():
            action = f"Create account folder {folder}" + (f" and record {agent.id} {location}" if existing is None else "") + "."
            prepare = Step(action, agent.id, folder, record)
        if self._tool.plugin is None:
            if prepare is not None:
                self._changes.steps.append(prepare)
            return
        origin = _plugins.Source.resolve(source or DEFAULT_SOURCE, "release", source is not None)
        catalog = load_catalog(origin.checkout or origin.location, origin.ref)
        entry = catalog_tool(catalog, self._tool.id)
        if _targets.is_default_folder(home, entry, folder) or any(
            other.id != agent.id and resolve_worker(settings, other.worker).kind != "ssh" and same_path(resolve_directory(folder), resolve_directory(_targets.account_folder(home, other)))
            for other in settings.agents
        ):
            raise LifecycleError(f"account {agent.id} shares {folder}; choose an account with a dedicated folder.")
        self._add_plugin_steps(entry, origin, needs_plugin=self._plugin_copy(entry, origin) is None, prepare=prepare)
        KnowledgePlanner(self._changes, home, settings, catalog).add_steps([agent], settings.knowledge_enabled, include_hub=False)

    def _plugin_copy(self, entry: CatalogTool, source: _plugins.Source) -> _targets.PluginCopy | None:
        command = _targets.account_command(self._home, entry, self._agent.command)
        if command is None:
            return None
        try:
            return _plugins.registered_copy(entry.model_copy(update={"command": command}), self._folder, source=source)
        except ERRORS:
            return None  # The account step reports the listing failure during apply.

    def _add_plugin_steps(self, entry: CatalogTool, source: _plugins.Source, *, needs_plugin: bool, prepare: Step | None) -> None:
        home, agent, folder = self._home, self._agent, self._folder
        command = _targets.account_command(home, entry, agent.command)
        steps = self._changes.steps
        if command is None and agent.command is None:
            steps.append(cli_step(home, entry, show_result=False))
        if prepare is not None:
            steps.append(prepare)
        profile = account_profile(home, folder, self._tool)
        actions = [f"Install legion for {entry.id} in {folder}"] if needs_plugin else []
        if profile is not None:
            pending, _ = profile.changes("preview")
            actions.extend(pending)
        if actions:
            action = partial(self._set_up, entry, profile, source, needs_plugin)
            steps.append(Step(" and ".join(actions), agent.id, folder, action))

    def _set_up(self, entry: CatalogTool, profile: Profile | None, source: _plugins.Source, needs_plugin: bool, say: Say) -> str:
        folder = self._folder
        command = _targets.account_command(self._home, entry, self._agent.command)
        if command is None:
            raise LifecycleError(f"{entry.id} command is missing; install it or repair the configured command.")
        if profile is not None:
            _, notices = profile.changes("apply")
            for notice in notices:
                say(f"skip: {notice} (already done)")
        entry = entry.model_copy(update={"command": command})
        if _plugins.registered_copy(entry, folder, source=source):
            say(f"skip: legion in {folder} (already done)")
            return "already done"
        if not needs_plugin:
            raise LifecycleError(f"Legion in {folder} changed; preview the command again.")
        return _plugins.install(entry, folder, source, say).summary

    def _record_account(self, before_record: Callable[[], None], _say: Say, *, after_record: Callable[[], None] | None = None) -> str:
        _accounts.record_profile(self._home, self._agent, self._existing, before_record, after_record=after_record)
        return "created" if self._existing is None else "ready"

    def _check_container(self, prerequisites: list[_container.Prerequisite]) -> None:
        if not prerequisites:
            # Verify that tools present at preview are still usable before recording the profile.
            _container.apply_prerequisites(prerequisites)
        _container.check_profile_access(_container.container_profile_folder(self._home, self._agent))

    def _prepare_container(self) -> None:
        _container.prepare_container_profile(self._home, self._agent)

    def _prepare_local(self) -> None:
        _launchers.target(self._agent, self._tool, self._home, registered=self._existing is not None)
        if self._tool.has_profile_folder:
            self._folder.mkdir(parents=True, exist_ok=True)

    def _recheck(self, run: Callable[[Say], str | StepResult], say: Say) -> str | StepResult:
        _accounts.check_profile(self._home, self._agent, self._existing)
        return run(say)


def _provision_container(prerequisites: list[_container.Prerequisite], _say: Say) -> str:
    for prerequisite in prerequisites:
        if prerequisite.owner_only:
            raise SecurityError(prerequisite.hint)
    _container.apply_prerequisites(prerequisites)
    return "verified"
