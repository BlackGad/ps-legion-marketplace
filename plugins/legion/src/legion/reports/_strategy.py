from dataclasses import dataclass, replace
from pathlib import Path

from legion.console import Lines, Section, View
from legion.core._home import legion_home
from legion.core._place import find_place
from legion.core._strategy_models import BacklogList, GoalList, GoalShow
from legion.reports._report import Reading, ReportError, report_errors
from legion.reports._strategy_view import backlog_view, goal_list_view, goal_show_view
from legion.services import strategy
from legion.services.repository._repository import MISSING_REPOSITORY_SETUP, repository_mode
from legion.services.strategy._write_inputs import Group


@dataclass
class StrategyReport:
    group: Group
    folder: Path
    all_items: bool
    identifier: str | None = None
    home: Path | None = None

    def read(self) -> Reading[GoalList | GoalShow | BacklogList]:
        with report_errors(strategy.StrategyError):
            place = find_place(self.folder, legion_home(self.home))
            if not place.sealed or repository_mode(place.main) == "none":
                raise ReportError(MISSING_REPOSITORY_SETUP)
            repo = place.main
            if self.group == "goals":
                data = strategy.goals_list(repo, self.all_items) if self.identifier is None else strategy.goals_show(repo, self.identifier, self.all_items)
            else:
                data = strategy.backlog_list(repo, self.all_items) if self.identifier is None else strategy.backlog_show(repo, self.identifier, self.all_items)
        messages = [f"problems: {'; '.join(data.problems)}"] if data.problems else []
        if data.interrupted:
            messages.extend(data.interrupted.split("\n"))
        return Reading(data, messages=messages)

    def view(self, reading: Reading[GoalList | GoalShow | BacklogList]) -> View:
        data = reading.data
        if isinstance(data, BacklogList):
            view = backlog_view(data)
        elif isinstance(data, GoalList):
            return goal_list_view(data)
        else:
            view = goal_show_view(data)
        if data.artifacts:
            lines = [f"{entry.id} (missing)" if entry.missing else f"{entry.title} · {entry.folder}" for entry in data.artifacts]
            return replace(view, pieces=[*view.pieces, Section("Artifacts"), Lines(lines)])
        return view
