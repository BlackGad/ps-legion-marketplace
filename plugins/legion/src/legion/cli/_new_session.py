import sys
from collections.abc import Callable
from dataclasses import replace

import click

from legion.cli._new_session_page import NewSessionPage
from legion.cli._output_options import color_enabled
from legion.console._page import discard_terminal_input
from legion.core import _settings_io
from legion.core._output import no_accounts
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
    if not terminal and not fully_specified:
        raise OverseerError(missing_options)
    settings = _settings_io.load_or_empty(home)
    if not settings.agents:
        message = no_accounts(owner_command)
        if not fully_specified:
            pages.no_accounts(message, first=first)
            if not first:
                click.echo(message, err=True)
                return None
        raise OverseerError(message)
    request = replace(request, folder=launch_folder(request.folder))

    def prepare(choice: GuardianChoice, first: bool) -> LaunchPlan | None:
        try:
            return prepare_launch(request, choice, stores, settings)
        except OverseerError as error:
            if not terminal or not error.accounts:
                raise
            name = choice.identity.name if choice.identity is not None else stores.guardians.guardian_name(choice.id)
            selected = pages.account(name, error.accounts, error.last, first=first)
        return prepare_launch(replace(request, account=selected), choice, stores, settings) if selected is not None else None

    if explicit is None and not terminal:
        raise OverseerError(missing_options)
    ready = pages.guardian(explicit, prepare, first=first) if explicit is None or (terminal and not fully_specified) else prepare(explicit, first)
    if ready is None:
        return None
    if terminal and not fully_specified:
        discard_terminal_input()
    first_run(stores.home)
    return _start.start_launch(ready, after_start=after_start, stores=stores)
