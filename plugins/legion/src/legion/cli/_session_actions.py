from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

from click import Abort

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
from legion.core._settings_io import load_or_empty
from legion.core._settings_models import Agent
from legion.services.channels._overseer import copy_accounts, guardian_name
from legion.services.sessions._session import activity_text, validate_title
from legion.services.sessions._session_copy import copy_session
from legion.services.sessions._session_rename import rename_session
from legion.services.sessions._session_row import SessionRow
from legion.services.sessions._session_store import delete_session, pin_session, read_session

COPY = "Continue existing session on another account…"


class SessionActions:
    def __init__(self, home: Path, *, color: bool) -> None:
        self.home = home
        self.color = color

    def group(
        self,
        sessions: list[SessionRow],
        open_session: Callable[[str], str | None],
        *,
        apply: Callable[[str, Callable[[], str | None]], None] | None = None,
        show_empty: bool = False,
    ) -> ActionGroup[str | None]:
        now = datetime.now(UTC)
        tools = account_tools(session.tool for session in sessions)
        actions = []
        for index, session in enumerate(sessions):
            short_id, *details = session_cells(session, now, tools.get(session.tool))
            shortcuts = []
            if apply is not None:
                next_id = sessions[min(index + 1, len(sessions) - 1)].id
                if next_id == session.id:
                    next_id = sessions[index - 1].id if index else ""
                shortcuts = [
                    Action("rename", Cell("Rename", role="hint"), partial(apply, session.id, partial(self.rename, session.id)), key="r"),
                    Action("pin", Cell("Unpin" if session.pinned else "Pin", role="hint"), partial(apply, session.id, partial(pin_session, self.home, session.id, not session.pinned)), key="p"),
                    Action("delete", Cell("Delete", role="danger"), partial(apply, session.id, partial(self.delete, session, next_id)), key="x"),
                ]
            actions.append(Action(session.id, short_id, partial(open_session, session.id), details, enter="Continue" if apply else "Select", shortcuts=shortcuts))
        return ActionGroup(actions, "Sessions", SESSION_COLUMNS, empty="No sessions yet." if show_empty else "", compact_columns=[0, 2, 4])

    def rename(self, session_id: str) -> None:
        session = read_session(self.home, session_id)
        view = View([Section("Rename session"), Lines(["Session title"])])
        answer = Page(view, color=self.color).read(session.title or "", prefill=True, validate=validate_title)
        if answer is not None:
            rename_session(self.home, session_id, answer)

    def delete(self, row: SessionRow, next_id: str) -> str | None:
        box = DangerBox(
            "Delete this session?",
            {"Title": row.title or "no work yet", "ID": Cell(row.id, role="id"), "Guardian": Cell(row.guardian_name, role="guardian"), "Last activity": activity_text(row.last_activity)},
            "This cannot be undone.",
            "delete",
        )
        if confirm_danger(box, color=self.color):
            delete_session(self.home, row.id)
            return next_id
        return None

    def choose_copy(self, sessions: list[SessionRow], launch: Callable[[str, Agent], None]) -> None:
        selected = ""
        view = View([Section(COPY), Lines(["Which session do you want to continue?"])])
        page = Page(view, [self.group(sessions, str)], color=self.color)
        while (action := page.choose(first=False, selected=selected)) is not None:
            identity = action()
            if identity is None:
                return
            selected = identity
            if (account := self.choose_account(selected)) is not None:
                launch(selected, account)
                return

    def navigation(
        self,
        sessions: list[SessionRow],
        *,
        show_all: Callable[[], None] | None,
        launch: Callable[[str, Agent], None],
        apply: Callable[[str, Callable[[], str | None]], None],
    ) -> list[ActionGroup[str | None]]:
        groups = []
        if show_all is not None:
            groups.append(ActionGroup([Action("all", Cell("Show all", role="side"), show_all, enter="Open")]))
        if sessions:
            groups.append(ActionGroup([Action("copy", Cell(COPY, role="hint"), partial(apply, "copy", partial(self.choose_copy, sessions, launch)), enter="Open")]))
        return groups

    def launch(self, session_id: str | None, run: Callable[[str | None], int | None], *, copy_to: Agent | None = None) -> int | None:
        if session_id is not None and copy_to is not None:
            return self.launch_copy(session_id, copy_to, run)
        discard_terminal_input()
        try:
            return run(session_id)
        except LaunchRefused as error:
            if session_id is None or error.accounts is None:
                raise
            account = self.choose_account(session_id, accounts=error.accounts, note=error.format_message())
        if account is None:
            return None
        return self.launch_copy(session_id, account, run)

    def launch_copy(self, session_id: str, account: Agent, run: Callable[[str | None], int | None]) -> int | None:
        copied = copy_session(self.home, session_id, account.tool, account.id)
        discard_terminal_input()
        try:
            result = run(copied.id)
        except (LaunchRefused, Abort):
            delete_session(self.home, copied.id)
            raise
        if result is None:
            delete_session(self.home, copied.id)
        return result

    def choose_account(self, session_id: str, *, accounts: Sequence[Agent] | None = None, note: str = "") -> Agent | None:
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
        return account
