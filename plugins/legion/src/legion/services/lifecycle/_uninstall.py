# Remove Legion: the plugins in each account folder, then the command and, with purge, its folders.

import os
from collections.abc import Callable
from contextlib import ExitStack, suppress
from functools import partial
from pathlib import Path

import click

from legion.core import _settings_io, _stop_event
from legion.core._apply import (
    Plan,
    Say,
    Step,
    StepResult,
    apply,
    raise_error,
)
from legion.core._home import home_path, is_reparse, owner_path_safe
from legion.core._plugin import DEFAULT_SOURCE
from legion.core._settings_models import PersonalisationSettings, ToolsCatalog
from legion.services.installation import _knowledge_hub, _user_path, _uv_tool
from legion.services.lifecycle import _plugins, _targets
from legion.services.lifecycle._catalog import load_catalog
from legion.services.lifecycle._errors import ERRORS
from legion.services.lifecycle._legion_command import COMMAND_TARGET


def uninstall(home: Path, *, purge: bool, dry_run: bool, yes: bool) -> int:
    _uv_tool.require_no_active_dispatches(home)
    changes = Plan("purge" if purge else "uninstall", notices=[f"Legion home: {home}"], dry_run=dry_run)
    catalog = load_catalog(DEFAULT_SOURCE, "release")
    settings = _load_settings(home, changes.notices)
    with ExitStack() as stop_cleanup:
        UninstallPlanner(changes, home, catalog, settings, stop_cleanup, purge=purge).add_steps()
        return apply(changes, yes=yes, errors=ERRORS).exit_code


def _load_settings(home: Path, notices: list[str]) -> PersonalisationSettings:
    try:
        return _settings_io.load_or_empty(home)
    except _settings_io.SettingsError as error:
        reason = " ".join(str(error).split()).split("; ", 1)[0]
        notices.append(f"skip: account folders (settings invalid: {reason})")
        return PersonalisationSettings.model_validate_json(_settings_io.EMPTY)


class UninstallPlanner:
    def __init__(self, changes: Plan, home: Path, catalog: ToolsCatalog, settings: PersonalisationSettings, stop_cleanup: ExitStack, *, purge: bool) -> None:
        self._changes = changes
        self._home = home
        self._catalog = catalog
        self._settings = settings
        self._stop_cleanup = stop_cleanup
        self._purge = purge

    def add_steps(self) -> None:
        self._add_plugin_steps()
        changes, home = self._changes, self._home
        legion = home / ".legion"
        hub_path = home_path(_knowledge_hub.HUB_PATH, home)
        hub = self._purge and os.path.lexists(hub_path)
        folders = self._purge_folders(keep_hub=hub) if self._purge else []
        path_lines = _user_path.remove(home, self._purge, dry_run=True)
        uv_preview = _uv_tool.uninstall(home, dry_run=True)
        if not (changes.steps or folders or hub or path_lines or uv_preview):
            changes.notices.append(f"skip: {changes.name} (already done)")
            return

        stopped = bool(uv_preview) or owner_path_safe(_stop_event.stop_path(home), home)
        if stopped:
            changes.steps.insert(0, Step("Stop running Legion sessions before removal", "sessions", home, self._stop_sessions, stop_on_failure=True, progress=_uv_tool.STOP_PROGRESS))

        preview = [*path_lines, *uv_preview.lines] if uv_preview else path_lines
        if folders or hub:
            preview.append(f"Remove folder: {legion}")
        if hub:
            preview.append(f"Asked separately: the knowledge hub in {hub_path}")
        line = "\n  ".join(preview) or "Finish uninstall"
        changes.steps.append(Step(line, COMMAND_TARGET, home, partial(self._hand_over, hub, stopped)))

    def _add_plugin_steps(self) -> None:
        changes = self._changes
        for removal in _targets.removal_targets(self._home, self._catalog, self._settings):
            entry = removal.tool
            folder = removal.folder
            if removal.command is None:
                changes.notices.append(f"skip: {entry.id} in {folder} (no command for this folder)")
                continue
            target = entry.model_copy(update={"command": removal.command})
            pin = self._catalog.wiki if removal.wiki_account is not None else None
            for recipe in (None, pin) if pin else (None,):
                plugin = "llm-wiki" if recipe else "legion"
                line = f"Remove {plugin} for {entry.id} in {folder}"
                label = f"{entry.id} {'llm-wiki' if recipe else 'Legion'} plugin setup"
                action: Callable[[Say], str]
                try:
                    arguments = _plugins.removal_steps(target, folder, recipe)
                except ERRORS as error:
                    action = partial(raise_error, error)
                else:
                    if not arguments:
                        changes.notices.append(f"skip: {plugin} for {entry.id} in {folder} (already done)")
                        continue
                    action = partial(_plugins.remove, target, folder, arguments, changes.dry_run)
                changes.steps.append(Step(line, label, folder, action))

    def _stop_sessions(self, _say: Say) -> str:
        if self._changes.dry_run:
            return "previewed"
        _uv_tool.prepare_uninstall(self._home)
        self._stop_cleanup.callback(_stop_event.clear_stop, self._home)
        return "stopped"

    def _hand_over(self, hub: bool, stopped: bool, say: Say) -> str | StepResult:
        home = self._home
        if self._changes.dry_run:
            return "previewed"
        for line in _user_path.remove(home, self._purge):
            say(line)
        with_knowledge = False
        if hub:
            hub_path = home_path(_knowledge_hub.HUB_PATH, home)
            with suppress(click.Abort):
                with_knowledge = click.confirm(f"Also delete the knowledge hub in {hub_path}? [y/N]", default=False, prompt_suffix=" ", show_default=False)
        if with_knowledge:
            lines: list[str] = []
            _knowledge_hub.purge(home, lines)
            for line in lines:
                say(line)
        remaining = self._purge_folders(keep_hub=hub and not with_knowledge) if self._purge else []
        result = _uv_tool.uninstall(home, stopped=stopped, purge=remaining, progress=say)
        if result is None:
            return "already done"
        self._stop_cleanup.pop_all()  # The uv handover owns the stop file now.
        return StepResult("removal scheduled" if result.state == "scheduled" else "removed", result.lines[-1])

    def _purge_folders(self, *, keep_hub: bool) -> list[Path]:
        legion = self._home / ".legion"
        if not os.path.lexists(legion):
            return []
        # Handover removes a linked Legion folder as a link.
        if is_reparse(legion) or not keep_hub:
            return [legion]
        return [child for child in legion.iterdir() if child.name != "knowledge"]
