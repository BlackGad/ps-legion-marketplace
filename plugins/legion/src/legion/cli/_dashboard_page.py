from dataclasses import replace
from functools import partial
from pathlib import Path

from legion.console import (
    Action,
    ListPiece,
    Section,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page
from legion.reports._dashboard import DashboardReport
from legion.reports._dashboard_view import (
    BY_GUARDIAN,
    BY_PROJECT,
    guardians_view,
    project_title,
    projects_view,
)
from legion.services.dashboard._models import DashboardProject


class DashboardPage:
    def __init__(self, report: DashboardReport, *, color: bool, interval: float = 2) -> None:
        self.report = report
        self.color = color
        self.interval = interval

    def show(self) -> None:
        projects = Page[str](View([Section(BY_PROJECT)]), color=self.color, switch_label="By project")
        overview = Page(View([Section(BY_GUARDIAN)]), color=self.color, alternate=projects, switch_label="By Guardian")
        selected = ""
        while action := overview.choose(first=False, selected=selected, reload=self.read, reload_interval=self.interval):
            selected = action() or ""

    def read(self) -> Page[str]:
        data = self.report.read().data
        projects = {project.id: project for project in data.projects}
        page = self._overview(guardians_view(data), projects, enter="Show project", switch_label="By Guardian")
        page.alternate = self._overview(projects_view(data), projects, enter="Open", switch_label="By project")
        return page

    def _overview(self, view: View, projects: dict[str, DashboardProject], *, enter: str, switch_label: str) -> Page[str]:
        groups: list[ActionGroup[str]] = []
        for piece in view.pieces[1:]:
            if isinstance(piece, ListPiece):
                actions: list[Action[str]] = []
                for index, row in enumerate(piece.rows):
                    choice = piece.choices.get(index)
                    if choice is None:
                        actions.append(Action("", row[0], None))
                        continue
                    project = projects.get(choice.target or "")
                    run = partial(self._open, project.path, project.name, choice.id) if project else lambda: ""
                    actions.append(Action(choice.id, row[0], run, enter=enter if project else ""))
                # A heading and its list share one group on the page.
                group = ActionGroup(actions, columns=piece.headers, empty=piece.empty, listing=piece)
                if groups and groups[-1].heading and groups[-1].listing is None:
                    group = replace(group, heading=groups.pop().heading)
            elif isinstance(piece, Section):
                group = ActionGroup([], heading=piece.title)
            else:
                group = ActionGroup([], content=View([piece]))
            groups.append(group)
        return Page(View(view.pieces[:1]), groups, color=self.color, switch_label=switch_label)

    def _open(self, path: Path, name: str, identity: str) -> str:
        report = DashboardReport(self.report.stores, self.report.letters, project=path)

        def reload() -> Page[str]:
            return Page(report.view(report.read()), color=self.color)

        Page[str](View([Section(project_title(name))]), color=self.color).choose(first=False, reload=reload, reload_interval=self.interval, scroll_view=True)
        return identity
