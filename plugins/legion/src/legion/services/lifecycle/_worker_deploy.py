# Set up an SSH worker.

from pathlib import Path

import click

from legion.core import _settings_io
from legion.core._apply import (
    Plan,
    Say,
    Step,
    StepResult,
)
from legion.core._output import error_line
from legion.services.dispatch import DispatchError
from legion.services.lifecycle._approval import apply_approved
from legion.services.lifecycle._errors import ERRORS
from legion.services.workers import WorkerError, _deploy, _setup


def remote_deploy(home: Path, alias: str, tools: list[str], ref: str, *, yes: bool, legion: str, approval: str | None) -> int:
    errors = (*ERRORS, DispatchError, WorkerError, ValueError)
    try:
        target = _deploy.inspect(home, _settings_io.load_or_empty(home), alias, tools, ref)
        version = target.before.version or "unavailable"
        protocol = target.protocol if target.protocol is not None else "unavailable"
        changes = Plan("deploy", notices=[f"Prepare SSH worker {alias} ({target.probe.system}, Legion {version}, protocol {protocol})."])
        changes.notices.extend(_setup.PREPARATION_NOTICES)

        def prepare(say: Say) -> StepResult:
            with target.locked(home, tools, say):
                after = target.prepare(home, say)
            return StepResult("verified", target.summary(after))

        changes.steps.append(Step(target.line(), alias, home, prepare))
        tool_flags = "".join(f" --tool {tool}" for tool in sorted(set(tools)))
        ref_flag = " --ref main" if ref == "main" else ""
        return apply_approved(changes, f"{legion} remote deploy {alias}{tool_flags}{ref_flag}", target.binding(), yes=yes, approval=approval, errors=errors, remote=True)
    except errors as error:
        click.echo(error_line(str(error)), err=True)
        return 1
