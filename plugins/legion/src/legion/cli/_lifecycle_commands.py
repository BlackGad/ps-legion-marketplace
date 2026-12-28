from contextlib import nullcontext
from functools import partial
from types import ModuleType
from typing import TYPE_CHECKING, Literal

import click

from legion.cli._command_context import owner_hint, select_home
from legion.core import _plugin
from legion.core._output import error_line
from legion.core._plugin import DEFAULT_SOURCE

if TYPE_CHECKING:
    from legion.core._apply import Results


@click.command("update", help="Check for updates, or update legion to the newest version of its track", short_help="Check for updates or update Legion")
@click.option("--check", is_flag=True, help="Check for updates without installing.")
@click.option("--force", is_flag=True, help="Check again even if today's result is cached; requires --check.")
@click.option("--json", "as_json", is_flag=True, help="Print the check result as JSON. Requires --check.")
@click.option("--source", default=DEFAULT_SOURCE)
@click.option("--ref", type=click.Choice(["release", "main"]), default="release")
@click.option("--dry-run", is_flag=True)
@click.option("--yes", is_flag=True, help="Confirm the update without prompting.")
@click.pass_context
def update(context: click.Context, check: bool, force: bool, as_json: bool, source: str, ref: str, dry_run: bool, yes: bool) -> None:
    if as_json and not check:
        raise click.UsageError("--json requires --check")
    if force and not check:
        raise click.UsageError("--force requires --check")
    select_home(context, as_json=as_json, dry_run=dry_run)
    if check:
        for flag in ("yes", "dry_run", "source", "ref"):
            if context.get_parameter_source(flag) == click.core.ParameterSource.COMMANDLINE:
                raise click.UsageError(f"--{flag.replace('_', '-')} cannot be used with --check")
        from legion.cli._answer import exit_with_error, print_answer
        from legion.services.installation import _update

        click.echo("Checking the stable release...", err=True)
        result = _update.get_update(_plugin.PLUGIN_ROOT, context.meta["session_home"], force=force)
        if result is None:
            if as_json:
                exit_with_error(context, _update.FAILURE)
            click.echo(error_line(_update.FAILURE), err=True)
            context.exit(1)
        if as_json:
            print_answer({"installed": result.installed, "available": result.available, "newer": result.newer})
            return
        if result.newer:
            click.echo("Run legion update to install the available release.")
        click.echo(f"Legion {result.installed} is installed. Stable release {result.available} is available.")
        return
    _run_lifecycle(context, "update", yes, source=source, ref=ref, dry_run=dry_run)


def _run_lifecycle(
    context: click.Context,
    intent: Literal["install", "update", "uninstall", "purge"],
    yes: bool,
    *,
    source: str = DEFAULT_SOURCE,
    ref: str = "release",
    dry_run: bool = False,
    knowledge: bool | None = None,
) -> None:
    from legion.core._apply import apply
    from legion.core._run import bound_commands

    # Loaded before a replacement, so the last step does not mix modules of two releases.
    from legion.reports import _proofs

    from legion.core._settings_io import load_or_empty
    from legion.services.installation import _tool_install, _uv_tool
    from legion.services.lifecycle import _install_plan, _plugins, _uninstall
    from legion.services.lifecycle._account_guidance import account_guidance
    from legion.services.lifecycle._errors import ERRORS, INSTALL_ERRORS
    from legion.services.lifecycle._legion_command import COMMAND_TARGET
    from legion.services.lifecycle._saved_path import saved_path
    from legion.services.lifecycle._version_stamp import VersionStamp

    home = context.meta["session_home"]

    if intent in ("uninstall", "purge"):
        click.echo("Checking Legion installations...", err=True)
    commands = bound_commands(_plugins.COMMAND_SECONDS) if intent == "update" else nullcontext()
    errors = INSTALL_ERRORS if intent == "install" else ERRORS
    try:
        with saved_path(), commands:
            if intent in ("uninstall", "purge"):
                context.exit(_uninstall.uninstall(home, purge=intent == "purge", dry_run=dry_run, yes=yes))
            changes = _install_plan.plan(
                home,
                intent,
                source=source,
                source_explicit=context.get_parameter_source("source") == click.core.ParameterSource.COMMANDLINE,
                ref=ref,
                dry_run=dry_run,
                knowledge=knowledge,
                yes=yes,
            )
            results = apply(changes, yes=yes, errors=errors, check_update=partial(_prove, context, _proofs))
            code = results.exit_code
            if intent == "install" and code == 0 and not (dry_run or results.declined):
                _prove(context, _proofs, results)
            if intent == "install" and code == 0 and COMMAND_TARGET in results.ready_targets:
                if any(step.target == COMMAND_TARGET for step in changes.steps):
                    VersionStamp(home).record_installed()
                if not load_or_empty(home, references=False).agents:
                    guidance = account_guidance(_tool_install.load_tools(), rejected_tools=changes.rejected_tools, legion=owner_hint(context))
                    click.echo("No accounts yet.\n" + "\n".join(guidance), err=True)
                _uv_tool.record_install_complete(home)
            if results.summary:
                click.echo(results.summary)
    except errors as error:
        message = " ".join(str(error).split())
        if intent == "update" and not message.startswith("Update failed"):
            message = f"Update failed. {message}"
        click.echo(error_line(message), err=True)
        context.exit(1)
    except Exception as error:
        if intent != "update":
            raise
        click.echo(error_line(f"Update failed. Unexpected error ({type(error).__name__})."), err=True)
        context.exit(1)
    context.exit(code)


def _prove(context: click.Context, proofs: ModuleType, results: "Results") -> None:
    command = owner_hint(context)
    if results.replacement_scheduled:
        click.echo(f"Run `{command} status --test` to check the new release once it is in place.")
        return
    click.echo(proofs.PROGRESS, err=True)
    for proof in proofs.run_proofs(context.meta["session_home"], command):
        click.echo(proofs.proof_line(proof))


@click.command("install", help="Install or repair Legion and its local accounts")
@click.option("--source", default=DEFAULT_SOURCE)
@click.option("--ref", type=click.Choice(["release", "main"]), default="release")
@click.option("--dry-run", is_flag=True)
@click.option("--yes", is_flag=True)
@click.option("--knowledge/--no-knowledge", default=None, help="Set whether accounts use llm-wiki.")
@click.pass_context
def install(context: click.Context, source: str, ref: str, dry_run: bool, yes: bool, knowledge: bool | None) -> None:
    select_home(context, dry_run=dry_run)
    _run_lifecycle(context, "install", yes, source=source, ref=ref, dry_run=dry_run, knowledge=knowledge)


@click.command("uninstall", help="Remove legion. Use --purge to also delete settings, notes and logins.", short_help="Remove Legion")
@click.option("--purge", is_flag=True)
@click.option("--dry-run", is_flag=True)
@click.option("--yes", is_flag=True)
@click.pass_context
def uninstall(context: click.Context, purge: bool, dry_run: bool, yes: bool) -> None:
    select_home(context, dry_run=dry_run)
    _run_lifecycle(context, "purge" if purge else "uninstall", yes, dry_run=dry_run)
