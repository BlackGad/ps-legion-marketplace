# Apply an account or worker plan that the owner approved by its fingerprint.

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial

import click

from legion.core._apply import (
    Plan,
    StepResult,
    apply,
    approved,
)
from legion.core._output import error_line
from legion.services.workers import _setup


@dataclass(frozen=True)
class Approval:
    yes: bool
    fingerprint: str | None

    def apply(self, changes: Plan, apply_command: str, binding: list[str], *, errors: tuple[type[Exception], ...], remote: bool = False, on_applied: Callable[[], None] | None = None) -> int:
        lines = [step.line for step in changes.steps]
        fingerprint = hashlib.sha256(json.dumps([apply_command, *binding, *changes.notices, *lines]).encode()).hexdigest()
        changed = self.fingerprint is not None and self.fingerprint != fingerprint
        command = f"{apply_command} --approval {fingerprint} --yes"
        if remote:
            return _apply_remote_plan(changes, command, yes=self.yes, changed=changed)
        if changes.steps and changes.retry_hint:
            changes.notices.append(f"Apply with: {command}")
        if changed:
            click.echo(error_line("The add plan changed. Review the current plan before applying."), err=True)
            for line in [*changes.notices, *lines]:
                click.echo(line)
            return 1
        for step in changes.steps:
            step.needs_yes = True
            step.stop_on_failure = True
        result = apply(changes, yes=self.yes, errors=errors)
        if on_applied is not None and changes.steps and not (result.declined or result.exit_code):
            on_applied()
        return result.exit_code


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
        if not approved():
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
