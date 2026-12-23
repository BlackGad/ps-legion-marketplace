from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from legion.cli.reports._report import Reading, report_errors

if TYPE_CHECKING:
    from legion.console import View
    from legion.core._strategy_models import BacklogList, GoalList, GoalShow


def strategy_reading[T: GoalList | GoalShow | BacklogList](data: T) -> Reading[T]:
    messages = [f"problems: {'; '.join(data.problems)}"] if data.problems else []
    if data.interrupted:
        messages.extend(data.interrupted.split("\n"))
    return Reading(data, messages=messages)


class GoalsReport:
    def __init__(self, repo: Path, all_items: bool, goal: str | None = None) -> None:
        self.repo = repo
        self.all_items = all_items
        self.goal = goal

    def read(self) -> Reading[GoalList | GoalShow]:
        from legion.services.strategy import StrategyError, goals_list, goals_show

        with report_errors(StrategyError):
            data = goals_list(self.repo, self.all_items) if self.goal is None else goals_show(self.repo, self.goal, self.all_items)
        return strategy_reading(data)

    def view(self, reading: Reading[GoalList | GoalShow]) -> View:
        from legion.cli._strategy_view import goal_list_view, goal_show_view
        from legion.core._strategy_models import GoalList

        data = reading.data
        return goal_list_view(data) if isinstance(data, GoalList) else goal_show_view(data)
