# The "Needs you" box: the requests that Guardians saved, in every form that the terminal draws.
from legion.console import Cell, Lines, View
from legion.console._box import Box
from legion.console._box_row import BoxRow
from legion.reports._dashboard_work import WorkCells, age_text, count
from legion.services.dashboard._models import DashboardNeed
from legion.services.sessions._session import activity_text

# Narrower than this, a line keeps its age beside the text and says "chat closed" below it.
_WIDE = 56


def need_summary(need: DashboardNeed, project: str = "") -> str:
    line = need.details.splitlines()[0] if need.details else ""
    return " · ".join(filter(None, [project, line]))


def needs_text(amount: int) -> str:
    return f"{amount} need{'s' if amount == 1 else ''} you"


def _panel(blocks: list[list[str | Cell]]) -> View:
    # One heading, then each request with a space between them.
    lines: list[str | Cell] = [Cell("Needs you", role="muted")]
    for index, block in enumerate(blocks):
        lines.extend([*([""] if index else []), *block])
    return View([Lines(lines)])


def total(needs: list[DashboardNeed]) -> int:
    return sum(not need.older for need in needs)


class _Needs:
    def __init__(self, cells: WorkCells, *, show_project: bool, show_guardian: bool, overview: bool, printed: bool, calm: bool) -> None:
        self.cells = cells
        self.projects = {project.id: project.name for project in cells.data.projects}
        self.show_project = show_project
        self.show_guardian = show_guardian
        self.calm = calm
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

        if self.calm:
            summary = need_summary(need, self.projects.get(need.project or "", "") if self.show_project else "")
            guardian = self.cells.names.get(need.guardian, need.guardian)
            return BoxRow(
                Cell(need.text, role="strong"),
                Cell(parts=[Cell(guardian, role="guardian"), Cell("  ›", role="owner")]),
                [*([Cell(summary, role="muted")] if summary else []), *link],
                f"need:{need.id}",
                _panel([detail]),
                link=need.link or "",
            )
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


def needs_box(cells: WorkCells, needs: list[DashboardNeed], *, show_project: bool = True, show_guardian: bool = True, overview: bool = False, printed: bool = False, calm: bool = False) -> Box:
    drawn = _Needs(cells, show_project=show_project, show_guardian=show_guardian, overview=overview, printed=printed, calm=calm)
    current = [need for need in needs if not need.older]
    lines = [drawn.detail(need) for need in current]
    rows = list(map(drawn.row, current, lines))
    detail = _panel(lines)
    amount = len(rows)
    if not rows:
        rows = [BoxRow(Cell("Nothing needs you", role="muted"))]
    footer = None
    if older := [need for need in needs if need.older]:
        footer = BoxRow(Cell(count(len(older), "older line"), role="muted"), id="older", detail=_panel([drawn.detail(need) for need in older]))
    return Box(
        "needs-you",
        Cell("Needs you" if amount else "", role="owner"),
        rows,
        Cell(str(amount), role="owner") if amount else Cell(),
        detail,
        attention=bool(amount),
        footer=footer,
        framed=bool(amount),
    )
