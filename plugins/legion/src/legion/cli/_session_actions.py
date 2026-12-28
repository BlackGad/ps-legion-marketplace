from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from functools import partial
from threading import Thread

from legion.cli._launch_refused import LaunchRefused
from legion.reports._name_cells import account_cell, account_tools
from legion.reports._session_view import SESSION_COLUMNS, earlier_account_cells, session_cells
from legion.reports._limits import LimitsReport
from legion.reports._report import ReportError
from legion.console import (
    Action,
    Cell,
    DangerBox,
    Facts,
    Lines,
    Section,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page, confirm_danger, discard_terminal_input
from legion.core._settings_io import load_or_empty
from legion.core._settings_models import Agent
from legion.services.accounts._overseer_eligibility import continuation_accounts
from legion.services.sessions._session import activity_text, validate_title
from legion.services.sessions._session_row import SessionRow
from legion.services.stores import Stores

ACCOUNT = "Continue on another account"


class SessionActions:
    def __init__(self, stores: Stores, command: str, *, color: bool) -> None:
        self.stores = stores
        self.command = command
        self.color = color

    def group(
        self,
        sessions: list[SessionRow],
        open_session: Callable[[str], str | None],
        *,
        apply: Callable[[str, Callable[[], str | None]], None],
        switch_account: Callable[[str, Agent], None],
        show_empty: bool = False,
        account_only: bool = False,
    ) -> ActionGroup[str | None]:
        now = datetime.now(UTC)
        tools = account_tools(session.tool for session in sessions)
        actions = []
        for index, session in enumerate(sessions):
            short_id, *details = session_cells(session, now, tools.get(session.tool))
            choose_account = partial(apply, session.id, partial(self.switch, session.id, switch_account))
            shortcuts = [Action("account", Cell(ACCOUNT, role="hint"), choose_account, key="a")]
            if not account_only:
                next_id = sessions[min(index + 1, len(sessions) - 1)].id
                if next_id == session.id:
                    next_id = sessions[index - 1].id if index else ""
                shortcuts.extend(
                    [
                        Action("rename", Cell("Rename", role="hint"), partial(apply, session.id, partial(self.rename, session.id)), key="r"),
                        Action(
                            "pin",
                            Cell("Unpin" if session.pinned else "Pin", role="hint"),
                            partial(apply, session.id, partial(self.stores.sessions.pin_session, session.id, not session.pinned)),
                            key="p",
                        ),
                        Action("delete", Cell("Delete", role="danger"), partial(apply, session.id, partial(self.delete, session, next_id)), key="x"),
                    ]
                )
            run = choose_account if account_only else partial(open_session, session.id)
            enter = "Choose account" if account_only else "Continue"
            actions.append(Action(session.id, short_id, run, details, enter=enter, shortcuts=shortcuts, detail_rows=earlier_account_cells(session, now)))
        return ActionGroup(actions, "Sessions", SESSION_COLUMNS, empty="No sessions yet." if show_empty else "", compact_columns=[0, 2, 4])

    def rename(self, session_id: str) -> None:
        session = self.stores.sessions.read(session_id)
        view = View([Section("Rename session"), Lines(["Session title"])])
        answer = Page(view, color=self.color).read(session.title or "", prefill=True, validate=validate_title)
        if answer is not None:
            self.stores.sessions.rename_session(session_id, answer)

    def delete(self, row: SessionRow, next_id: str) -> str | None:
        box = DangerBox(
            "Delete this session?",
            {"Title": row.title or "no work yet", "ID": Cell(row.id, role="id"), "Guardian": Cell(row.guardian_name, role="guardian"), "Last activity": activity_text(row.last_activity)},
            "This cannot be undone.",
            "delete",
        )
        if confirm_danger(box, color=self.color):
            self.stores.sessions.delete(row.id)
            return next_id
        return None

    def switch(self, session_id: str, launch: Callable[[str, Agent], None]) -> None:
        if (account := self.choose_account(session_id)) is not None:
            launch(session_id, account)

    def launch(self, session_id: str | None, run: Callable[[str | None, Agent | None], int | None], account: Agent | None = None) -> int | None:
        discard_terminal_input()
        try:
            return run(session_id, account)
        except LaunchRefused as error:
            if session_id is None or account is not None or error.accounts is None:
                raise
            account = self.choose_account(session_id, accounts=error.accounts, note=error.format_message())
        if account is None:
            return None
        discard_terminal_input()
        return run(session_id, account)

    def choose_account(self, session_id: str, *, accounts: Sequence[Agent] | None = None, note: str = "") -> Agent | None:
        session = self.stores.sessions.read(session_id)
        current = session.latest.account if session.latest else ""
        if accounts is None:
            accounts = continuation_accounts(load_or_empty(self.stores.home), current, session.latest.tool if session.latest else "")
        heading = f"{session_id} / {ACCOUNT}" if current else f"{session_id} / Choose an account"
        name = self.stores.guardians.guardian_name(session.guardian)
        summary: dict[str, str | Cell] = {"Title": session.title or "no work yet", "Guardian": name}
        if session.latest:
            summary["Now on"] = account_cell(current, session.latest.tool, account_tools([session.latest.tool]).get(session.latest.tool)) if current else Cell("")
        facts = Facts(summary)
        if not accounts:
            lines = [note, "No other account is available.", f"Run {self.command} account add to see the tools."]
            Page(View([Section(heading), facts, Lines([line for line in lines if line])]), color=self.color).choose(first=False)
            return None

        previous = {}
        for conversation in session.conversations:
            previous.setdefault((conversation.account, conversation.tool), conversation.last_activity)
        order = {key: index for index, key in enumerate(previous)}
        tools = account_tools(agent.tool for agent in accounts)
        rows = []
        for agent in sorted(accounts, key=lambda item: order.get((item.id, item.tool), len(order))):
            used = previous.get((agent.id, agent.tool))
            since = f"was here {activity_text(used).removeprefix('active ')}" if used else ""
            rows.append(Action(agent.id, account_cell(agent.id, agent.tool, tools.get(agent.tool)), partial(str, agent.id), [Cell(since, role="muted")], enter="Continue"))
        previews: dict[str, Cell] = {}

        def load_previews(invalidate: Callable[[], None]) -> None:
            def read() -> None:
                try:
                    report = LimitsReport(self.stores.home, [agent.id for agent in accounts])
                    previews.update(report.capacity())
                except (OSError, ReportError, RuntimeError, ValueError):
                    for agent in accounts:
                        previews[agent.id] = Cell("not known", role="muted")
                invalidate()

            Thread(target=read, daemon=True).start()

        page = Page(View([Section(heading), facts, Lines([note] if note else [])]), [ActionGroup(rows, "Continue on")], color=self.color)
        selected = page.choose(first=False, previews=previews, load_previews=load_previews)
        if selected is None:
            return None
        identifier = selected()
        return next(agent for agent in accounts if agent.id == identifier)
