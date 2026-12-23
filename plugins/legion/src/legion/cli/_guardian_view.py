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
from legion.core._session import activity_text


def guardian_view(guardians: list[GuardianRow], *, legion: str = "legion") -> View:
    if not guardians:
        return View([Lines([], empty=f"No Guardians yet. Run {legion} to set one up.")])
    now = datetime.now(UTC)
    rows = [
        [
            Cell(guardian.id),
            Cell(guardian.name or ""),
            Cell("; ".join(guardian.duties)),
            Cell(activity_text(guardian.last_activity, now) if guardian.last_activity is not None else "none"),
        ]
        for guardian in guardians
    ]
    pieces: list[Piece] = [Section("Guardians"), ListPiece(["ID", "Name", "Duties", "Last activity"], rows)]
    problems = [guardian.problem for guardian in guardians if guardian.problem is not None]
    if problems:
        pieces.append(Section("Problems"))
        pieces.extend(Problem(problem["problem"].rstrip(".") + ".", problem["fix"].rstrip(".") + ".") for problem in problems)
    return View(pieces)
