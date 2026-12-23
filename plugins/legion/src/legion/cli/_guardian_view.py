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


def guardian_view(guardians: list[GuardianRow], *, legion: str = "legion") -> View:
    if not guardians:
        return View([Lines([], empty=f"No Guardians yet. Run {legion} to set one up.")])
    rows = [
        [
            Cell(guardian.id),
            Cell(guardian.name or ""),
            Cell("; ".join(guardian.duties)),
            Cell(", ".join(guardian.running_sessions) or "none"),
        ]
        for guardian in guardians
    ]
    pieces: list[Piece] = [Section("Guardians"), ListPiece(["ID", "Name", "Duties", "Running sessions"], rows)]
    problems = [guardian.problem for guardian in guardians if guardian.problem is not None]
    if problems:
        pieces.append(Section("Problems"))
        pieces.extend(Problem(problem["problem"].rstrip(".") + ".", problem["fix"].rstrip(".") + ".") for problem in problems)
    return View(pieces)
