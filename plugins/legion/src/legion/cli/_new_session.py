import sys
from collections.abc import Callable
from dataclasses import replace
from functools import partial

import click

from legion.cli._launch_prompt import ask_pairing, check_pairing_request
from legion.cli._new_session_page import NewSessionPage
from legion.cli._output_options import color_enabled
from legion.console._page import discard_terminal_input
from legion.core import _settings_io, _stop_event
from legion.core._output import error_line, no_accounts
from legion.services.channels._pairing import pairing_options
from legion.services.guardians._guardian_choice import GuardianChoice
from legion.services.guardians._overseer_error import OverseerError
from legion.services.launch import _start
from legion.services.launch._plan import LaunchPlan, prepare_launch
from legion.services.launch._request import LaunchRequest, launch_folder
from legion.services.lifecycle._first_run import first_run
from legion.services.stores import Stores


def new_session(
    request: LaunchRequest,
    stores: Stores,
    *,
    owner_command: str,
    no_color: bool,
    first: bool = True,
    after_start: Callable[[], None] | None = None,
) -> int | None:
    home = stores.home
    interactive_input = sys.stdin.isatty()
    terminal = interactive_input and sys.stdout.isatty()
    explicit = request.guardian
    fully_specified = bool(explicit and explicit.id and request.account)
    pages = NewSessionPage(stores.guardians, color=color_enabled(sys.stdout, no_color=no_color))
    missing_options = f"Without a terminal, run {owner_command} --guardian <id> --account <id> or {owner_command} --session <short id>"
    request.check_channels()
    explicit_pair = request.pairing
    if not terminal and explicit_pair is None and not fully_specified:
        raise OverseerError(missing_options)
    settings = _settings_io.load_or_empty(home)
    if not settings.agents and explicit_pair is None:
        message = no_accounts(owner_command)
        if not fully_specified:
            pages.no_accounts(message, first=first)
            if not first:
                click.echo(message, err=True)
                return None
        raise OverseerError(message)
    request = replace(request, folder=launch_folder(request.folder))
    if explicit_pair is not None:
        check_pairing_request(settings, home, explicit_pair, account=request.account, tool=request.tool, terminal=interactive_input, owner_command=owner_command)

    def prepare(choice: GuardianChoice, first: bool) -> LaunchPlan | None:
        pairing = explicit_pair
        console_only = request.no_channel
        if choice.selection == "first" and pairing is None and not (request.channels or console_only):
            kinds = pairing_options(settings, choice.id, request.account, request.tool)
            if kinds:
                pairing = ask_pairing(settings, stores.guardians, choice.id, kinds)
                console_only = pairing is None and not any(row.guardian == choice.id for row in settings.channels)
        chosen = replace(request, no_channel=console_only, pairing=pairing)
        try:
            return prepare_launch(chosen, choice, stores, settings)
        except OverseerError as error:
            if not terminal or not error.accounts:
                raise
            name = choice.identity.name if choice.identity is not None else stores.guardians.guardian_name(choice.id)
            selected = pages.account(name, error.accounts, error.last, first=first)
        return prepare_launch(replace(chosen, account=selected), choice, stores, settings) if selected is not None else None

    if explicit is None and not terminal:
        raise OverseerError(missing_options)
    ready = pages.guardian(explicit, prepare, first=first) if explicit is None or (terminal and not fully_specified) else prepare(explicit, first)
    if ready is None:
        return None
    if terminal and not fully_specified:
        discard_terminal_input()
    return _start_prepared(ready, stores, explicit_pair=explicit_pair is not None, after_start=after_start)


def _start_prepared(ready: LaunchPlan, stores: Stores, *, explicit_pair: bool, after_start: Callable[[], None] | None) -> int:
    pairing_command = "this again"
    if not explicit_pair and ready.pairing is not None:
        pairing_command = f"legion --pair {ready.pairing.channel} --kind {ready.pairing.kind}"
    finish_update = None if explicit_pair else partial(first_run, stores.home)
    code = _start.start_launch(ready, pairing_command=pairing_command, finish_update=finish_update, after_start=after_start, stores=stores)
    if ready.pairing is not None and code and not _stop_event.stop_raised(stores.home):
        click.echo(error_line(f"the launch failed with exit code {code}"), err=True)
    return code
