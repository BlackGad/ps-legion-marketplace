from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

from legion.cli._launch_refused import LaunchRefused
from legion.cli._name_cells import account_tools
from legion.cli._new_session_page import NewSessionPage
from legion.cli._session_view import SESSION_COLUMNS, session_cells
from legion.console import (
    Action,
    Cell,
    DangerBox,
    Lines,
    Section,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page, confirm_danger, discard_terminal_input
from legion.core._session import activity_text, validate_title
from legion.core._session_copy import copy_session
from legion.core._session_rename import rename_session
from legion.core._session_row import SessionRow
from legion.core._session_store import delete_session, pin_session, read_session
from legion.core._settings_io import load_or_empty
from legion.core._settings_models import Agent
from legion.services.channels._overseer import copy_accounts, guardian_name

COPY = "Continue existing session on another account…"


def session_list_view(*, show_all: bool, message: str, warnings: list[str], command: str) -> View:
    notes: list[str | Cell] = [Cell(message, role="danger")] if message else []
    notes.extend(warnings[:1])
    if len(warnings) > 1:
        notes.append(f"{len(warnings) - 1} more: {command} session list")
    return View([Section("All sessions"), Lines(notes)] if show_all else [Lines(notes)], header=not show_all)


class SessionActions:
    def __init__(self, home: Path, *, color: bool) -> None:
        self.home = home
        self.color = color

    def group(
        self,
        sessions: list[SessionRow],
        open_session: Callable[[str], None],
        *,
        apply: Callable[[str, Callable[[], None]], None] | None = None,
        show_empty: bool = False,
    ) -> ActionGroup[None]:
        now = datetime.now(UTC)
        tools = account_tools(session.tool for session in sessions)
        actions = []
        for session in sessions:
            short_id, *details = session_cells(session, now, tools.get(session.tool))
            shortcuts = []
            if apply is not None:
                shortcuts = [
                    Action("rename", Cell("Rename", role="hint"), partial(apply, session.id, partial(self.rename, session.id)), key="r"),
                    Action("pin", Cell("Unpin" if session.pinned else "Pin", role="hint"), partial(apply, session.id, partial(pin_session, self.home, session.id, not session.pinned)), key="p"),
                    Action("delete", Cell("Delete", role="danger"), partial(apply, session.id, partial(self.delete, session)), key="x"),
                ]
            actions.append(Action(session.id, short_id, partial(open_session, session.id), details, enter="Continue" if apply else "Select", shortcuts=shortcuts))
        return ActionGroup(actions, "Sessions", SESSION_COLUMNS, empty="No sessions yet." if show_empty else "", compact_columns=[0, 2, 4])

    def rename(self, session_id: str) -> None:
        session = read_session(self.home, session_id)
        view = View([Section("Rename session"), Lines(["Session title"])])
        answer = Page(view, color=self.color).read(session.title or "", prefill=True, validate=validate_title)
        if answer is not None:
            rename_session(self.home, session_id, answer)

    def delete(self, row: SessionRow) -> None:
        box = DangerBox(
            "Delete this session?",
            {"Title": row.title or "no work yet", "ID": row.id, "Guardian": row.guardian_name, "Last activity": activity_text(row.last_activity)},
            "This cannot be undone.",
            "delete",
        )
        if confirm_danger(box, color=self.color):
            delete_session(self.home, row.id)

    def choose_copy(self, sessions: list[SessionRow]) -> str | None:
        selected = ""

        def select(identity: str) -> None:
            nonlocal selected
            selected = identity

        view = View([Section(COPY), Lines(["Which session do you want to continue?"])])
        action = Page(view, [self.group(sessions, select)], color=self.color).choose(first=False)
        if action is not None:
            action()
        return self.copy(selected) if selected else None

    def navigation(
        self,
        sessions: list[SessionRow],
        *,
        show_all: Callable[[], None] | None,
        launch: Callable[[str], None],
        apply: Callable[[str, Callable[[], None]], None],
    ) -> list[ActionGroup[None]]:
        def choose_copy() -> None:
            if (copied := self.choose_copy(sessions)) is not None:
                launch(copied)

        groups = []
        if show_all is not None:
            groups.append(ActionGroup([Action("all", Cell("Show all", role="side"), show_all, enter="Open")]))
        if sessions:
            groups.append(ActionGroup([Action("copy", Cell(COPY, role="side"), partial(apply, "copy", choose_copy), enter="Open")]))
        return groups

    def launch(self, session_id: str | None, run: Callable[[str | None], int | None]) -> int | None:
        discard_terminal_input()
        try:
            return run(session_id)
        except LaunchRefused as error:
            if session_id is None or error.accounts is None:
                raise
            copied = self.copy(session_id, accounts=error.accounts, note=error.format_message())
        if copied is None:
            return None
        discard_terminal_input()
        return run(copied)

    def copy(self, session_id: str, *, accounts: Sequence[Agent] | None = None, note: str = "") -> str | None:
        source = read_session(self.home, session_id)
        if accounts is None:
            accounts = copy_accounts(load_or_empty(self.home), source.account)
        if not accounts:
            view = View([Section(COPY), Lines([line for line in (note, "No other account is available.") if line])])
            Page(view, color=self.color).choose(first=False)
            return None
        name = guardian_name(self.home, source.guardian)
        selected = NewSessionPage(self.home, color=self.color).account(name, accounts, None, first=False, heading=COPY, note=note)
        if selected is None:
            return None
        account = next(agent for agent in accounts if agent.id == selected)
        return copy_session(self.home, source.id, account.tool, account.id).id
