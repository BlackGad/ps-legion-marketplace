# The "Needs you" box: the lines that Guardians saved and the letters, in every form that the terminal draws.
from datetime import UTC, datetime

from legion.console import Cell, Lines, View
from legion.console._box import Box
from legion.console._box_row import BoxRow
from legion.reports._dashboard_work import WorkCells, age_text, count
from legion.services.dashboard._models import DashboardLetter, DashboardNeed
from legion.services.sessions._session import activity_text

# Narrower than this, a line keeps its age beside the text and says "chat closed" below it.
_WIDE = 56


def needs_text(amount: int) -> str:
    return f"{amount} need{'s' if amount == 1 else ''} you"


def _panel(blocks: list[list[str | Cell]]) -> View:
    # One heading, then each line or letter with a space between them.
    lines: list[str | Cell] = [Cell("Needs you", role="muted")]
    for index, block in enumerate(blocks):
        lines.extend([*([""] if index else []), *block])
    return View([Lines(lines)])


def total(needs: list[DashboardNeed], letters: list[DashboardLetter] | None) -> int:
    return sum(not need.older for need in needs) + len(letters or [])


class _Needs:
    def __init__(self, cells: WorkCells, *, show_project: bool, show_guardian: bool, overview: bool, printed: bool) -> None:
        self.cells = cells
        self.projects = {project.id: project.name for project in cells.data.projects}
        self.show_project = show_project
        self.show_guardian = show_guardian
        self.overview = overview  # All work, where a wide line says beside its age that the chat is closed.
        self.printed = printed  # Printed once, so the link stands in the list.

    def _where(self, need: DashboardNeed, *, closed: bool) -> list[Cell]:
        parts = []
        if self.show_project and need.project:
            parts.append(Cell(self.projects[need.project], role="id"))
        if self.show_guardian:
            parts.append(Cell(self.cells.names.get(need.guardian, need.guardian), role="guardian"))
        if closed and need.chat_closed:
            parts.append(Cell("chat closed", role="muted"))
        return [piece for part in parts for piece in (Cell(" · ", role="muted"), part)][1:]

    def detail(self, need: DashboardNeed) -> list[str | Cell]:
        now = self.cells.data.read_at
        lines: list[str | Cell] = [
            Cell(need.text, role="strong"),
            Cell(parts=self._where(need, closed=True)),
            Cell(f"Last confirmed {activity_text(need.confirmed, now, clock=True)}", role="muted"),
        ]
        if need.details:
            lines.extend(["", *need.details.split("\n")])
        if need.link:
            lines.extend(["", need.link])
        return lines

    def row(self, need: DashboardNeed, detail: list[str | Cell]) -> BoxRow:
        age = age_text(need.confirmed, self.cells.data.read_at)
        link = [Cell(f"  {need.link}", role="muted")] if self.printed and need.link else []

        def notes(*, closed: bool) -> list[Cell]:
            where = self._where(need, closed=closed)
            return [*([Cell("  ", parts=where)] if where else []), *link]

        wide_value = f"chat closed · {age}" if self.overview and need.chat_closed else age
        return BoxRow(
            Cell(need.text, mark="bullet"),
            Cell(wide_value, role="muted"),
            notes(closed=not self.overview),
            f"need:{need.id}",
            _panel([detail]),
            link=need.link or "",
            compact_value=Cell(age, role="muted"),
            compact_notes=notes(closed=True),
            compact_below=_WIDE,
        )

    def letter_detail(self, letter: DashboardLetter) -> list[str | Cell]:
        data = self.cells.data
        to = self.cells.names.get(letter.guardian, letter.guardian) if letter.guardian else self.projects.get(letter.project or "", "Unassigned")
        lines: list[str | Cell] = [
            Cell(self.title(letter), role="strong"),
            Cell(f"{letter.sender or 'Unknown sender'} → {to}", role="guardian"),
            Cell("Written " + activity_text(datetime.fromtimestamp(letter.saved_at, UTC), data.read_at, clock=True), role="muted"),
            Cell(letter.reason, role="owner"),
        ]
        if preview := data.letter_previews.get(letter.id):
            lines.append(Cell(preview))
        return lines

    def title(self, letter: DashboardLetter) -> str:
        if not self.show_project and letter.guardian:
            return f"Letter to {self.cells.names.get(letter.guardian, letter.guardian)}"
        where = self.projects.get(letter.project or "")
        return f"Letter in {where}" if where else "Letter"

    def letter(self, letter: DashboardLetter, detail: list[str | Cell]) -> BoxRow:
        return BoxRow(Cell(self.title(letter), mark="bullet"), Cell(letter.reason, role="owner"), id=f"letter:{letter.id}", detail=_panel([detail]))


def needs_box(
    cells: WorkCells, needs: list[DashboardNeed], letters: list[DashboardLetter] | None, *, show_project: bool = True, show_guardian: bool = True, overview: bool = False, printed: bool = False
) -> Box:
    drawn = _Needs(cells, show_project=show_project, show_guardian=show_guardian, overview=overview, printed=printed)
    current = [need for need in needs if not need.older]
    lines = [drawn.detail(need) for need in current]
    mail = [drawn.letter_detail(letter) for letter in letters or []]
    rows = [*map(drawn.row, current, lines), *map(drawn.letter, letters or [], mail)]
    detail = _panel([*lines, *mail])
    amount = len(rows)
    if not rows:
        rows = [BoxRow(Cell("Nothing needs you" if letters is not None else "Not known", role="muted"))]
    footer = None
    if older := [need for need in needs if need.older]:
        footer = BoxRow(Cell(count(len(older), "older line"), role="muted"), id="older", detail=_panel([drawn.detail(need) for need in older]))
    return Box("needs-you", Cell("Needs you"), rows, Cell(str(amount), role="owner") if amount else Cell(), detail, footer=footer)
