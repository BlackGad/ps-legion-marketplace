# Apply an approved plan and report each step's result.

import os
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path

import click

from legion.core._output import error_line, list_lines

Say = Callable[[str], None]
_progress = partial(click.echo, err=True)
_DRY_RUN_RESULT = "Nothing changed (dry run)."


@dataclass
class StepResult:
    result: str
    summary: str | None = None
    ready: bool = True
    loads_skills: bool = True
    scheduled: bool = False


@dataclass
class Step:
    line: str
    target: str
    folder: Path
    run: Callable[[Say], str | StepResult]
    needs_yes: bool = True
    stop_on_failure: bool = False
    progress: str | None = None
    loads_skills: bool = True
    show_result: bool = True


@dataclass
class Failure:
    target: str
    reason: str
    folder: Path | None = None

    @property
    def location(self) -> str:
        return f"{self.target} in {self.folder}" if self.folder is not None else self.target


@dataclass
class Plan:
    name: str
    steps: list[Step] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)
    dry_run: bool = False
    summary: str | None = None
    source_label: str | None = None
    failures: list[Failure] = field(default_factory=list)
    current_targets: set[str] = field(default_factory=set)
    rejected_tools: set[str] = field(default_factory=set)
    update_retry: str = "Run legion update again."
    retry_hint: bool = True


@dataclass
class Results:
    failures: list[Failure]
    ready_targets: set[str] = field(default_factory=set)
    summary: str | None = None
    declined: bool = False
    # The command replaces itself after this process ends.
    replacement_scheduled: bool = False

    @property
    def exit_code(self) -> int:
        return int(bool(self.failures))


def approved() -> bool:
    click.echo("Apply? [y/N]")
    try:
        answer = sys.stdin.readline() if sys.stdin is not None else ""
    except (EOFError, OSError, ValueError):
        answer = ""
    return answer.strip().lower() in ("y", "yes")


# The action of a step whose plan already failed.
def raise_error(error: Exception, _say: Say) -> str:
    raise error


# `check_update` runs after a successful update, before its result line.
def apply(changes: Plan, *, yes: bool = False, errors: tuple[type[Exception], ...] = (OSError,), check_update: Callable[[Results], None] = lambda _: None) -> Results:
    for notice in changes.notices:
        click.echo(notice)
    if changes.name == "update":
        return _apply_update(changes, yes, errors, check_update)
    if not (changes.steps or changes.failures):
        if changes.dry_run:
            click.echo(_DRY_RUN_RESULT)
            return Results([])
        results = Results([], changes.current_targets.copy())
        summary = changes.summary or "Nothing to do."
        if changes.name == "install":
            results.summary = summary
        else:
            click.echo(summary)
        return results
    if not approve_plan(changes, yes=yes):
        return Results([], declined=True)
    if changes.dry_run and changes.name == "install":
        click.echo(_DRY_RUN_RESULT)
        return Results(list(changes.failures))
    results = apply_steps(changes, errors=errors)
    if results.failures:
        _progress(error_line(f"{changes.name.capitalize()} failed."))
    return results


def approve_plan(changes: Plan, *, yes: bool, say: Say = click.echo) -> bool:
    say(f"{changes.name.capitalize()} plan:")
    if changes.source_label:
        say(f"  Source: {changes.source_label}")
    for failure in changes.failures:
        say(f"  Cannot install {failure.location}. {failure.reason}")
    for step in changes.steps:
        say(f"  {step.line}")
    needs_yes = (changes.name == "install" and bool(changes.steps)) or any(step.needs_yes for step in changes.steps)
    if not (yes or changes.dry_run) and needs_yes:
        try:
            accepted = approved()
        except KeyboardInterrupt:
            if changes.retry_hint:
                raise
            accepted = False
        if not accepted:
            flag = "-Yes" if os.environ.get("LEGION_BOOTSTRAP_POWERSHELL") == "1" else "--yes"
            say(f"Nothing changed. Run again with {flag} to apply." if changes.retry_hint else "Nothing changed.")
            return False
    return True


def apply_steps(changes: Plan, *, errors: tuple[type[Exception], ...] = (OSError,), say: Say = click.echo) -> Results:
    results = Results(list(changes.failures), changes.current_targets.copy())
    rows = [("Target", "Folder", "Result")]
    rows.extend((failure.target, str(failure.folder or ""), f"failed: {failure.reason}") for failure in changes.failures)
    summary = changes.summary
    step_output = say if changes.dry_run else _progress
    for step in changes.steps:
        if not changes.dry_run:
            _progress(step.progress or step.line)
        try:
            outcome = step.run(step_output)
        except errors as error:
            result = f"failed: {' '.join(str(error).split())}"
            results.failures.append(Failure(step.target, result))
            rows.append((step.target, str(step.folder), result))
            if step.stop_on_failure:
                break
        else:
            if isinstance(outcome, str):
                outcome = StepResult(outcome)
            result = outcome.result
            summary = outcome.summary or summary
            results.replacement_scheduled |= outcome.scheduled
            if outcome.ready and not changes.dry_run:
                results.ready_targets.add(step.target)
            if step.show_result:
                rows.append((step.target, str(step.folder), result))
    if not changes.dry_run or results.failures:
        for line in list_lines("Results:", rows):
            say(line)
        if not results.failures:
            summary = summary or f"{changes.name.capitalize()} completed."
            if changes.name == "install":
                results.summary = summary
            else:
                say(summary)
    else:
        say(_DRY_RUN_RESULT)
    return results


def _apply_update(changes: Plan, yes: bool, errors: tuple[type[Exception], ...], check: Callable[[Results], None]) -> Results:
    results = Results(list(changes.failures))
    needs_yes = any(step.needs_yes for step in changes.steps)
    if needs_yes:
        click.echo("Planned changes")
        for step in changes.steps:
            if step.needs_yes:
                click.echo(f"  {step.line}")
    if changes.dry_run or not changes.steps:
        _report_unchanged_update(results, changes.dry_run, check)
        return results
    if needs_yes and not yes and not approved():
        click.echo("Update declined. Nothing changed.")
        results.declined = True
        return results
    updated = False
    relaunch = False
    scheduled = None
    for step in changes.steps:
        if step.progress:
            _progress(step.progress)
        try:
            outcome = step.run(_progress)
        except errors as error:
            reason = " ".join(str(error).split())
            results.failures.append(Failure(step.target, reason))
            _progress(f"{step.target} failed: {reason.rstrip('.')}.")
            if step.stop_on_failure:
                break
        else:
            if isinstance(outcome, str):
                outcome = StepResult(outcome)
            if outcome.scheduled:
                results.replacement_scheduled = True
                scheduled = outcome.summary
            changed = outcome.result not in ("already done", "off", "skipped", "skipped (no successful plugin copy)")
            updated = updated or changed
            relaunch = relaunch or (changed and step.loads_skills and outcome.loads_skills)
    _finish_update(results, updated, relaunch, scheduled, changes.update_retry, check)
    return results


def _report_unchanged_update(results: Results, dry_run: bool, check: Callable[[Results], None]) -> None:
    if results.failures:
        _progress(error_line("Update failed." if dry_run else "Update failed. Nothing changed."))
    if dry_run:
        click.echo(_DRY_RUN_RESULT)
    elif not results.failures:
        check(results)
        click.echo("Legion is already up to date.")


def _finish_update(results: Results, updated: bool, relaunch: bool, scheduled: str | None, retry: str, check: Callable[[Results], None]) -> None:
    if not results.failures:
        check(results)
    if relaunch:
        when = "After the command replacement succeeds, relaunch" if scheduled else "Relaunch"
        targets = "for the updated targets " if results.failures else ""
        click.echo(f"{when} open Legion sessions {targets}to load the new skills.")
    if scheduled:
        if results.failures:
            _progress("Error: Update incomplete. Run legion update again after the command replacement.")
        click.echo(scheduled)
    elif results.failures:
        _progress(error_line(f"Update incomplete. Earlier steps may have succeeded. {retry}".rstrip()))
    else:
        click.echo("Legion updated." if updated else "Legion is already up to date.")
