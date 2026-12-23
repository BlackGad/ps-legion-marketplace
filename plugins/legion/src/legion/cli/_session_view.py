from datetime import UTC, datetime, timedelta

from rich.cells import cell_len, set_cell_size

from legion.console import (
    Cell,
    Lines,
    ListPiece,
    Section,
    View,
)
from legion.core._session_row import SessionRow

SESSION_COLUMNS = ["ID", "Guardian", "Title", "Account", "Last used"]


def _age(last_used: datetime, now: datetime) -> str:
    minutes = (now - last_used) // timedelta(minutes=1)
    if minutes < 1:
        return "just now"
    if minutes < 60:
        return f"{minutes} min ago"
    hours = minutes // 60
    if hours < 24:
        return f"{hours} hr ago"
    days = hours // 24
    return f"{days} {'day' if days == 1 else 'days'} ago"


def _title_cell(title: str) -> Cell:
    compact_width = 30
    if cell_len(title) <= compact_width:
        return Cell(title)
    return Cell(title, short=set_cell_size(title, compact_width - 1).rstrip() + "…")


def session_cells(session: SessionRow, now: datetime) -> list[Cell]:
    return [
        Cell(session.id),
        Cell(session.guardian_name),
        _title_cell(session.title or "no work yet"),
        Cell(session.account, role="account"),
        Cell(_age(session.last_used, now)),
    ]


def session_view(sessions: list[SessionRow], *, legion: str = "legion") -> View:
    if not sessions:
        return View([Lines([], empty=f"No sessions yet. Run {legion} to start one.")])
    now = datetime.now(UTC)
    rows = []
    for session in sessions:
        *identity, used = session_cells(session, now)
        rows.append([*identity, Cell(session.folder.name or session.folder.anchor), used, Cell("yes" if session.running else "no")])
    *identity_columns, used_column = SESSION_COLUMNS
    return View([Section("Sessions"), ListPiece([*identity_columns, "Folder", used_column, "Running"], rows)])
