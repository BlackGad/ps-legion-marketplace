from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from legion.cli.reports._goals import roadmap_folder, strategy_reading
from legion.cli.reports._report import Reading, report_errors

if TYPE_CHECKING:
    from legion.console import View
    from legion.core._strategy_models import BacklogList


class BacklogReport:
    def __init__(self, repo: Path, all_items: bool, item: str | None = None, *, home: Path | None = None) -> None:
        self.repo = repo
        self.home = home
        self.all_items = all_items
        self.item = item

    def read(self) -> Reading[BacklogList]:
        from legion.services.strategy import StrategyError, backlog_list, backlog_show

        with report_errors(StrategyError):
            repo = roadmap_folder(self.repo, self.home)
            data = backlog_list(repo, self.all_items) if self.item is None else backlog_show(repo, self.item, self.all_items)
        return strategy_reading(data)

    def view(self, reading: Reading[BacklogList]) -> View:
        from legion.cli._strategy_view import backlog_view

        return backlog_view(reading.data)
