# Plan the Legion command, its service registration and the version record.

from dataclasses import replace
from functools import cmp_to_key, partial
from pathlib import Path

import click

from legion.core import _run
from legion.core._apply import (
    Failure,
    Plan,
    Say,
    Step,
    StepResult,
    raise_error,
)
from legion.core._plugin import PLUGIN_ROOT
from legion.core._service_contract import CHECK_UNAVAILABLE
from legion.services.installation import _uv_tool
from legion.services.installation._command_plan import CommandPlan
from legion.services.installation._installed_host import START_SERVICE, InstalledHost
from legion.services.installation._update import compare_versions
from legion.services.lifecycle import _plugins, _targets
from legion.services.lifecycle._version_stamp import VersionStamp

COMMAND_TARGET = "legion command"


class LegionCommandPlanner:
    def __init__(self, changes: Plan, home: Path, source: _plugins.Source, *, finishing: bool) -> None:
        self._changes = changes
        self._home = home
        self._source = source
        # The plugin copies on disk before the plan, and the copies that its steps leave.
        self._found: list[_targets.PluginCopy] = []
        self._installed: list[_targets.PluginCopy] = []
        self._finishing = finishing
        self._checkout_root = source.checkout / "plugins/legion" if source.checkout else None
        self._stamp = VersionStamp(home)
        self.replaces_command = False
        self.saved_tool_cleanup: Step | None = None

    def record_found(self, copy: _targets.PluginCopy) -> None:
        self._found.append(copy)

    def record_installed(self, copy: _targets.PluginCopy) -> None:
        self._installed.append(copy)

    def add_steps(self, *, fallback: bool, plugins_may_change: bool) -> list[Path]:
        changes, home, source = self._changes, self._home, self._source
        updating = changes.name == "update"
        if fallback and source.explicit and not source.checkout:
            if updating:
                changes.notices.append("The Legion command uses the bundled copy because no coding CLI can use the selected marketplace.")
            else:
                changes.source_label = (changes.source_label or str(source.location)) + " (no available CLI for this marketplace; the command uses the bundled copy)"
        if updating:
            click.echo("Checking the installed Legion command...", err=True)
        uv = _uv_tool.find_uv()
        if uv is None:
            if not updating:
                changes.failures.append(Failure(COMMAND_TARGET, _uv_tool.UV_MISSING, home))
            elif plugins_may_change or fallback or self._found:
                error = _uv_tool.UvToolError(_uv_tool.UV_MISSING)
                changes.steps.append(Step(_uv_tool.UV_MISSING, COMMAND_TARGET, home, partial(raise_error, error)))
            return []
        if not (fallback or (self._found if updating else self._installed) or plugins_may_change):
            if not updating:
                changes.notices.append("skip: legion command (no successful plugin copy)")
            return []
        expected_root = self._checkout_root or (_newest(self._found).root if self._found else PLUGIN_ROOT)
        receipt = f"{self._checkout_root}\n{source.digest}" if self._checkout_root else None
        try:
            plan = _uv_tool.plan_command(uv, expected_root, home, receipt, updating=updating, update_shell=not updating)
        except _run.CommandTimeoutError:
            raise _run.CommandTimeoutError("Update failed while checking the installed Legion command (timed out).") from None
        conditional = plugins_may_change and self._checkout_root is None
        self.replaces_command = plan.replace or conditional
        if updating and not self.replaces_command and (saved := _uv_tool.saved_tool_paths(uv)) is not None:
            self.saved_tool_cleanup = Step(
                "Remove saved Legion files", COMMAND_TARGET, home, partial(_uv_tool.clean_saved_tool, saved), needs_yes=False, progress="Removing saved Legion files...", loads_skills=False
            )
        if notice := plan.notice:
            changes.notices.append(notice)
        self._add_command_steps(plan, expected_root, fallback=fallback, conditional=conditional)
        return [expected_root] if plan.replace and not conditional else []

    def _installed_root(self, fallback: bool) -> Path | None:
        if self._installed or fallback:
            return self._checkout_root or (_newest(self._installed).root if self._installed else PLUGIN_ROOT)
        return None

    def _add_command_steps(self, plan: CommandPlan, expected_root: Path, *, fallback: bool, conditional: bool) -> None:
        changes = self._changes
        service = plan.service_to_start
        replaces_command = plan.replace or conditional
        stamp = not (plan.updating or self._finishing or changes.failures)
        if replaces_command or plan.repair_path or (stamp and not self._stamp.records(plan.version)):
            lines = [_command_description(plan, conditional=conditional, stamp=stamp)]
            if replaces_command and plan.notice is None:
                lines.append(f"{START_SERVICE} if needed" if conditional else START_SERVICE)
            if changes.dry_run and not plan.updating:
                lines.extend(_uv_tool.preview_command(expected_root, plan))
            command_plan = plan if replaces_command else replace(plan, service_check=None)
            run = partial(self._run_command, fallback, command_plan, conditional)
            changes.steps.append(Step("\n  ".join(lines), COMMAND_TARGET, self._home, run, progress=None if command_plan.updating else lines[0]))
            if replaces_command:
                return
        elif not plan.updating:
            changes.current_targets.add(COMMAND_TARGET)
            changes.notices.append(f"skip: legion command {plan.version} (already done)")
            if not self._finishing and (notice := _uv_tool.path_notice(plan.uv, plan.version)):
                changes.notices.append(notice)
            if not changes.failures:
                changes.notices.append("skip: version record (already done)")
        if service is not None:
            changes.steps.append(Step(START_SERVICE, "Legion service", self._home, partial(_start_service, service), progress="Applying service registration...", loads_skills=False))

    def _run_command(self, fallback: bool, plan: CommandPlan, conditional: bool, say: Say) -> StepResult:
        home = self._home
        root = self._installed_root(fallback)
        if root is None:
            return StepResult("skipped (no successful plugin copy)", ready=False)
        applied = plan
        if conditional and _uv_tool.plugin_version(root) != plan.version:
            applied = _uv_tool.plan_command(plan.uv, root, home, plan.receipt, updating=plan.updating, update_shell=plan.update_shell)
            if plan.service_check == CHECK_UNAVAILABLE:
                applied = replace(applied, service_check=CHECK_UNAVAILABLE)
        try:
            outcome = _uv_tool.apply_command(root, home, applied, say)
        except _uv_tool.UvToolError as error:
            if error.recovery:
                self._changes.update_retry = ""
            raise
        if outcome.state == "scheduled":
            result = "scheduled" if plan.updating else f"replacement scheduled. See {home / _uv_tool.HANDOVER_LOG}."
            return StepResult(result, outcome.lines[-1], ready=False, scheduled=True)
        if outcome.state == "not on PATH" or (outcome.state == "already done" and not plan.updating):
            say(outcome.lines[-1])
        return StepResult(f"installed ({applied.version})" if outcome.state == "installed" else outcome.state, loads_skills=applied.replace)


def _start_service(service: InstalledHost, say: Say) -> str:
    return "started" if service.register(say) else "skipped"


def _command_description(plan: CommandPlan, *, conditional: bool, stamp: bool) -> str:
    if conditional:
        line = "Install or refresh the Legion command from the resulting plugin version if needed"
    elif plan.replace and plan.updating:
        return f"Replace the Legion command with version {plan.version}."
    elif plan.replace:
        line = "Refresh the legion command with uv (running Legion sessions end before replacement) and put uv's tool folder on your PATH if needed"
    elif plan.repair_path:
        line = "Put uv's tool folder on your PATH if needed"
    else:
        return "Record the installed Legion version"
    return f"{line} and record the installed version" if stamp else line


def _newest(roots: list[_targets.PluginCopy]) -> _targets.PluginCopy:
    return max(roots, key=cmp_to_key(lambda left, right: compare_versions(left.version, right.version)))
