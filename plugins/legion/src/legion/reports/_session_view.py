from datetime import UTC, datetime

from legion.reports._name_cells import account_cell, account_tools, activity_cell
from legion.console import (
    Cell,
    Lines,
    ListPiece,
    Section,
    View,
)
from legion.core._settings_models import ToolDescriptor
from legion.services.sessions._session import activity_text
from legion.services.sessions._session_row import SessionRow

SESSION_COLUMNS = ["ID", "Guardian", "Title", "Account", "Last activity"]


def session_list_view(*, show_all: bool, message: str, warnings: list[str], command: str, notice: Cell | None = None) -> View:
    notes: list[str | Cell] = [notice] if notice is not None else []
    if message:
        notes.append(Cell(message, role="danger"))
    notes.extend(warnings[:1])
    if len(warnings) > 1:
        notes.append(f"{len(warnings) - 1} more: {command} session list")
    return View([Section("All sessions"), Lines(notes)] if show_all else [Lines(notes)], header=not show_all)


def session_cells(session: SessionRow, now: datetime, descriptor: ToolDescriptor | None) -> list[Cell]:
    return [
        Cell(session.id, role="id", parts=[Cell(" "), Cell(role="muted", mark="bullet")] if session.pinned else []),
        Cell(session.guardian_name, role="guardian"),
        Cell(session.title or "no work yet", role="title"),
        account_cell(session.account, session.tool, descriptor) if session.account else Cell(""),
        activity_cell(session.last_activity, now),
    ]


def earlier_account_cells(session: SessionRow, now: datetime) -> list[list[Cell]]:
    seen = {session.account}
    rows = []
    for conversation in session.conversations:
        if not conversation.account or conversation.account in seen:
            continue
        seen.add(conversation.account)
        rows.append(
            [
                Cell(""),
                Cell(""),
                Cell(""),
                Cell(f"↳ {conversation.account}", role="muted"),
                Cell(activity_text(conversation.last_activity, now).removeprefix("active "), role="muted"),
            ]
        )
    return rows


def session_view(sessions: list[SessionRow], *, legion: str = "legion") -> View:
    if not sessions:
        return View([Lines([], empty=f"No sessions yet. Run {legion} to start one.")])
    now = datetime.now(UTC)
    tools = account_tools(session.tool for session in sessions)
    rows = []
    for session in sessions:
        *identity, used = session_cells(session, now, tools.get(session.tool))
        folder = session.folder
        rows.append([*identity, Cell(folder.name or folder.anchor if folder else "", role="id"), used])
        for *account, activity in earlier_account_cells(session, now):
            rows.append([*account, Cell(""), activity])
    *columns, used_column = SESSION_COLUMNS
    return View([Section("Sessions"), ListPiece([*columns, "Folder", used_column], rows)])
