from datetime import UTC, datetime

from legion.console import (
    Cell,
    Lines,
    ListPiece,
    Piece,
    Problem,
    Section,
    View,
)
from legion.core._guardian_row import GuardianRow
from legion.cli._name_cells import activity_cell

GUARDIAN_COLUMNS = ["ID", "Name", "Duties", "Last activity"]


def _duties(duties: list[str]) -> Cell:
    if not duties:
        return Cell()
    lines = [Cell(parts=[Cell(" ", mark="bullet", role="muted"), Cell(duty)]) for duty in duties[:3]]
    if len(duties) > 3:
        lines.append(Cell(parts=[Cell("  "), Cell(f"{len(duties) - 3} more", mark="more", role="muted")]))
    return Cell(parts=lines[0].parts, below=lines[1:], word_limit=True)


def guardian_cells(guardian: GuardianRow, now: datetime) -> list[Cell]:
    return [
        Cell(guardian.id, role="id"),
        Cell(guardian.name or "", role="guardian"),
        _duties(guardian.duties),
        activity_cell(guardian.last_activity, now),
    ]


def guardian_view(guardians: list[GuardianRow], *, legion: str = "legion") -> View:
    if not guardians:
        return View([Lines([], empty=f"No Guardians yet. Run {legion} to set one up.")])
    now = datetime.now(UTC)
    rows = [guardian_cells(guardian, now) for guardian in guardians]
    pieces: list[Piece] = [Section("Guardians"), ListPiece(GUARDIAN_COLUMNS, rows, separate_rows=True)]
    problems = [guardian.problem for guardian in guardians if guardian.problem is not None]
    if problems:
        pieces.append(Section("Problems"))
        pieces.extend(Problem(problem["problem"].rstrip(".") + ".", problem["fix"].rstrip(".") + ".") for problem in problems)
    return View(pieces)
