# Finish an updated plugin on its first session: run the steps that need no approval and name the others.

from functools import partial
from pathlib import Path

import click

from legion.core import _settings_io
from legion.core._apply import Plan, apply_steps, approve_plan
from legion.core._home import run_folder, settings_path
from legion.core._plugin import PLUGIN_ROOT
from legion.services.installation import _uv_tool
from legion.services.lifecycle._errors import INSTALL_ERRORS
from legion.services.lifecycle._install_plan import plan
from legion.services.lifecycle._saved_path import saved_path
from legion.services.lifecycle._version_stamp import VersionStamp

NEEDS_INSTALL = "Some steps need approval. Run legion install."


def first_run(home: Path, *, report_settings_errors: bool = True) -> None:
    stamp = VersionStamp(home)
    if not settings_path(home).is_file() or (not run_folder(home).is_dir() and not stamp.exists()):
        return
    say = partial(click.echo, err=True)
    try:
        version = _uv_tool.plugin_version(PLUGIN_ROOT)
        if stamp.records(version):
            return
        with saved_path():
            changes = plan(home, "install", finishing=True)
            pending = [step for step in changes.steps if step.needs_yes]
            safe = Plan("finish", [step for step in changes.steps if not step.needs_yes])
            if safe.steps:
                approve_plan(safe, yes=True, say=say)
                failures = apply_steps(safe, errors=INSTALL_ERRORS, say=say).failures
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
            stamp.write(version)
    except INSTALL_ERRORS as error:
        settings_error = isinstance(error, _settings_io.SettingsError) or isinstance(error.__cause__, _settings_io.SettingsError)
        if report_settings_errors or not settings_error:
            click.echo(f"First-run check: {' '.join(str(error).split())}", err=True)
