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


@dataclass
class StepResult:
    result: str
    summary: str | None = None
    ready: bool = True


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


@dataclass
class Results:
    failures: list[Failure]
    ready_targets: set[str] = field(default_factory=set)

    @property
    def exit_code(self) -> int:
        return int(bool(self.failures))


def _approved() -> bool:
    click.echo("Apply? [y/N]")
    try:
        answer = sys.stdin.readline() if sys.stdin is not None else ""
    except (EOFError, OSError, ValueError):
        answer = ""
    return answer.strip().lower() in ("y", "yes")


def apply(
    changes: Plan,
    *,
    yes: bool = False,
    say: Say = click.echo,
    progress: Say = _progress,
    errors: tuple[type[Exception], ...] = (OSError,),
) -> Results:
    for notice in changes.notices:
        say(notice)
    if changes.name == "update":
        return _apply_update(changes, yes, say, progress, errors)
    if not (changes.steps or changes.failures):
        say("Nothing changed (dry run)." if changes.dry_run else changes.summary or "Nothing to do.")
        return Results([], set() if changes.dry_run else changes.current_targets.copy())
    if not approve_plan(changes, yes=yes, say=say):
        return Results([])
    if changes.dry_run and changes.name == "install":
        say("Nothing changed (dry run).")
        return Results(list(changes.failures))
    return apply_steps(changes, say=say, progress=progress, errors=errors)


def approve_plan(changes: Plan, *, yes: bool, say: Say = click.echo) -> bool:
    say(f"{changes.name.capitalize()} plan:")
    if changes.source_label:
        say(f"  Source: {changes.source_label}")
    for failure in changes.failures:
        say(f"  Cannot install {failure.location}. {failure.reason}")
    for step in changes.steps:
        say(f"  {step.line}")
    needs_yes = (changes.name == "install" and bool(changes.steps)) or any(step.needs_yes for step in changes.steps)
    if not (yes or changes.dry_run) and needs_yes and not _approved():
        flag = "-Yes" if os.environ.get("LEGION_BOOTSTRAP_POWERSHELL") == "1" else "--yes"
        say(f"Nothing changed. Run again with {flag} to apply.")
        return False
    return True


def apply_steps(changes: Plan, *, say: Say = click.echo, progress: Say = _progress, errors: tuple[type[Exception], ...] = (OSError,)) -> Results:
    results = Results(list(changes.failures), changes.current_targets.copy())
    rows = [("Target", "Folder", "Result")]
    rows.extend((failure.target, str(failure.folder or ""), f"failed: {failure.reason}") for failure in changes.failures)
    summary = changes.summary
    step_output = say if changes.dry_run else progress
    for step in changes.steps:
        if not changes.dry_run:
            progress(step.line)
        try:
            outcome = step.run(step_output)
        except errors as error:
            result = f"failed: {' '.join(str(error).split())}"
            results.failures.append(Failure(step.target, result))
            if step.stop_on_failure:
                rows.append((step.target, str(step.folder), result))
                break
        else:
            if isinstance(outcome, str):
                outcome = StepResult(outcome)
            result = outcome.result
            summary = outcome.summary or summary
            if outcome.ready and not changes.dry_run:
                results.ready_targets.add(step.target)
        rows.append((step.target, str(step.folder), result))
    if not changes.dry_run or results.failures:
        for line in list_lines("Results:", rows):
            say(line)
        if results.failures:
            progress(error_line(f"{changes.name.capitalize()} failed."))
        else:
            say(summary or f"{changes.name.capitalize()} completed.")
    else:
        say("Nothing changed (dry run).")
    return results


def _apply_update(changes: Plan, yes: bool, say: Say, progress: Say, errors: tuple[type[Exception], ...]) -> Results:
    results = Results(list(changes.failures))
    if changes.steps:
        say("Planned changes")
        for step in changes.steps:
            if step.needs_yes:
                say(f"  {step.line}")
    if changes.dry_run or not changes.steps:
        if results.failures:
            progress(error_line("Update failed. Nothing changed."))
        elif changes.dry_run:
            say("Preview complete. Nothing changed.")
        else:
            say("Legion is already up to date.")
        return results
    if not yes and not _approved():
        say("Update declined. Nothing changed.")
        return results
    updated = False
    relaunch = False
    scheduled = None
    for step in changes.steps:
        if step.progress:
            progress(step.progress)
        try:
            outcome = step.run(progress)
        except errors as error:
            reason = " ".join(str(error).split())
            results.failures.append(Failure(step.target, reason))
            progress(error_line(f"{step.target} failed: {reason.rstrip('.')}."))
            if step.stop_on_failure:
                break
        else:
            if isinstance(outcome, StepResult):
                if outcome.result == "scheduled":
                    scheduled = outcome.summary
                outcome = outcome.result
            changed = outcome not in ("already done", "off", "skipped (no successful plugin copy)")
            updated = updated or changed
            relaunch = relaunch or (changed and step.loads_skills)
    _finish_update(say, progress, results, updated, relaunch, scheduled)
    return results


def _finish_update(say: Say, progress: Say, results: Results, updated: bool, relaunch: bool, scheduled: str | None) -> None:
    if relaunch:
        when = "After the command replacement succeeds, relaunch" if scheduled else "Relaunch"
        targets = "for the updated targets " if results.failures else ""
        say(f"{when} open Legion sessions {targets}to load the new skills.")
    if scheduled:
        if results.failures:
            progress("Some targets failed. Run legion update again after the command replacement.")
        say(scheduled)
    elif results.failures:
        progress(error_line("Update incomplete. Earlier steps may have succeeded. Run legion update again."))
    else:
        say("Legion updated." if updated else "Legion is already up to date.")
