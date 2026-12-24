from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from legion.cli.reports._report import Reading, ReportError, report_errors
from legion.core._home import legion_home, resolve_directory, same_path
from legion.core._place import Place, find_place
from legion.services.repository._repository import MISSING_REPOSITORY_SETUP, repository_mode

if TYPE_CHECKING:
    from legion.console import View
    from legion.core._strategy_models import BacklogList, GoalList, GoalShow


def strategy_reading[T: GoalList | GoalShow | BacklogList](data: T) -> Reading[T]:
    messages = [f"problems: {'; '.join(data.problems)}"] if data.problems else []
    if data.interrupted:
        messages.extend(data.interrupted.split("\n"))
    return Reading(data, messages=messages)


def roadmap_folder(folder: Path, home: Path | None) -> Path:
    folder = resolve_directory(folder)
    selected_home = resolve_directory(legion_home(home))
    if Place(folder, folder, at_home=same_path(folder, selected_home)).sealed:
        return folder
    place = find_place(folder, selected_home)
    if place.sealed and repository_mode(place.main) != "none":
        return place.main
    raise ReportError(MISSING_REPOSITORY_SETUP)


class GoalsReport:
    def __init__(self, repo: Path, all_items: bool, goal: str | None = None, *, home: Path | None = None) -> None:
        self.repo = repo
        self.home = home
        self.all_items = all_items
        self.goal = goal

    def read(self) -> Reading[GoalList | GoalShow]:
        from legion.services.strategy import StrategyError, goals_list, goals_show

        with report_errors(StrategyError):
            repo = roadmap_folder(self.repo, self.home)
            data = goals_list(repo, self.all_items) if self.goal is None else goals_show(repo, self.goal, self.all_items)
        return strategy_reading(data)

    def view(self, reading: Reading[GoalList | GoalShow]) -> View:
        from legion.cli._strategy_view import goal_list_view, goal_show_view
        from legion.core._strategy_models import GoalList

        data = reading.data
        return goal_list_view(data) if isinstance(data, GoalList) else goal_show_view(data)
