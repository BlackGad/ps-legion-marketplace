import sys
from collections.abc import Callable, Mapping
from concurrent.futures import Future
from datetime import UTC, datetime
from pathlib import Path
from threading import Event

from click import ClickException

from legion.cli._output_options import color_enabled
from legion.cli._session_view import SESSION_COLUMNS, session_cells
from legion.console import (
    Action,
    Cell,
    Lines,
    Section,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page, discard_terminal_input
from legion.core._session_row import SessionRow, session_rows

RECENT = 5


class LaunchRefused(ClickException):
    pass


def _session_group(sessions: list[SessionRow]) -> ActionGroup:
    now = datetime.now(UTC)
    actions = []
    for session in sessions:
        short_id, *details = session_cells(session, now)
        if session.running:
            details[-1] = Cell(f"{details[-1].text} · running")
        actions.append(Action(session.id, short_id, details))
    return ActionGroup(actions, "Sessions", SESSION_COLUMNS, empty="No sessions yet.")


def start_page(home: Path, *, no_color: bool, launch: Callable[[str | None], int | None], views: Mapping[str, Callable[[Callable[[], bool]], View]]) -> int:
    color = color_enabled(sys.stdout, no_color=no_color)
    stop = Event()
    pending: dict[str, Future[View]] = {}
    root_selection = "new"
    all_selection = ""
    show_all = False
    message = ""
    while True:
        warnings: list[str] = []
        rows = session_rows(home, warnings.append)
        heading = "All sessions" if show_all else "Legion"
        notes = [Cell(message or warnings[0], role="danger")] if message or warnings else []
        view = View([Section(heading), Lines(notes)])
        groups = [_session_group(rows if show_all else rows[:RECENT])]
        if not show_all:
            groups.insert(0, ActionGroup([Action("new", Cell("New session", role="add"))]))
            if len(rows) > RECENT:
                groups.append(ActionGroup([Action("all", Cell("Show all", role="side"))]))
            groups.append(ActionGroup([Action(name, Cell(name)) for name in views], "Legion views"))
        selected = Page(view, groups, color=color).choose(first=not show_all, selected=all_selection if show_all else root_selection)
        message = ""
        if selected is None:
            if not show_all:
                return 0
            show_all = False
            continue
        if show_all:
            all_selection = selected
        else:
            root_selection = selected
        if selected == "all":
            show_all = True
            all_selection = ""
        elif selected in views:
            existing = pending.get(selected)
            page = Page(View([Section(selected)]), color=color)
            pending[selected] = page.show(lambda read=views[selected], stopped=stop.is_set: read(stopped), pending=existing if existing is not None and not existing.done() else None)
        else:
            stop.set()
            pending.clear()
            stop = Event()
            discard_terminal_input()
            try:
                code = launch(None if selected == "new" else selected)
            except LaunchRefused as error:
                message = error.format_message()
            else:
                if code is not None:
                    return code
