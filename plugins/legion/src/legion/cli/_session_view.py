from datetime import UTC, datetime

from legion.console import (
    Cell,
    Lines,
    ListPiece,
    Section,
    View,
)
from legion.core._session import activity_text
from legion.core._session_row import SessionRow

SESSION_COLUMNS = ["ID", "Guardian", "Title", "Account", "Last activity"]


def session_cells(session: SessionRow, now: datetime) -> list[Cell]:
    return [
        Cell(session.id),
        Cell(session.guardian_name),
        Cell(session.title or "no work yet", role="title"),
        Cell(session.account, role="account"),
        Cell(activity_text(session.last_activity, now)),
    ]


def session_view(sessions: list[SessionRow], *, legion: str = "legion") -> View:
    if not sessions:
        return View([Lines([], empty=f"No sessions yet. Run {legion} to start one.")])
    now = datetime.now(UTC)
    rows = []
    for session in sessions:
        *identity, used = session_cells(session, now)
        rows.append([*identity, Cell(session.folder.name or session.folder.anchor), used])
    *identity_columns, used_column = SESSION_COLUMNS
    return View([Section("Sessions"), ListPiece([*identity_columns, "Folder", used_column], rows)])
