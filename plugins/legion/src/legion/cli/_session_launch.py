from dataclasses import replace

import click

from legion.cli._launch_refused import LaunchRefused
from legion.core import _settings_io
from legion.core._generated import owner_shell_literal
from legion.core._home import resolve_directory
from legion.core._output import error_line
from legion.core._settings_models import Agent
from legion.services.guardians._overseer_error import OverseerError
from legion.services.launch._request import LaunchRequest
from legion.services.stores import Stores


def launch_selected(
    selected: str | None,
    selected_account: Agent | None = None,
    *,
    request: LaunchRequest,
    stores: Stores,
    owner_command: str,
    no_color: bool,
    interactive_page: bool,
) -> int | None:
    from legion.services.accounts._accounts import AccountError
    from legion.services.accounts._launchers import LauncherError, NewTerminalError
    from legion.services.repository._repository import RepositoryError

    if selected is not None:
        request = replace(
            request,
            session_id=selected,
            account=selected_account.id if selected_account is not None else request.account,
            tool=selected_account.tool if selected_account is not None else request.tool,
        )

    started = False

    def mark_started() -> None:
        nonlocal started
        started = True

    try:
        if (session_id := request.session_id) is not None:
            from legion.services.launch import _start
            from legion.services.launch._session import prepare_continuation

            plan = prepare_continuation(request, session_id, stores)
            return _start.start_launch(plan, after_start=mark_started, stores=stores)
        from legion.cli._new_session import new_session

        return new_session(request, stores, owner_command=owner_command, no_color=no_color, first=not interactive_page, after_start=mark_started)
    except NewTerminalError as error:
        if interactive_page:
            raise LaunchRefused(f"{error} Open a new terminal, run {owner_command} there and choose again.") from None
        command = owner_command
        if request.session_id:
            command += f" --session {request.session_id}"
        else:
            command += f" --repo {owner_shell_literal(str(resolve_directory(request.folder)))}"
            if request.guardian:
                command += f" --guardian {request.guardian.id}"
            if request.tool:
                command += f" --tool {request.tool}"
        if request.account:
            command += f" --account {request.account}"
        raise LaunchRefused(error.retry(None if request.arguments else command)) from None
    except (AccountError, LauncherError, RepositoryError, _settings_io.SettingsError, OverseerError, OSError, ValueError) as error:
        message = error_line(str(error)).removeprefix("Error: ")
        if interactive_page and not started:
            accounts = error.accounts if request.session_id is not None and isinstance(error, OverseerError) else None
            raise LaunchRefused(message, accounts=accounts) from None
        if request.session_id is not None and isinstance(error, OverseerError) and error.accounts is not None:
            message += " Run `legion`, pick the session and choose an account."
        raise click.ClickException(message) from None
