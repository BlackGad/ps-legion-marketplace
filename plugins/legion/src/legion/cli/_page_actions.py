from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from legion.cli._launch_refused import LaunchRefused
from legion.console import Action, Cell
from legion.core._output import error_line
from legion.core._settings_io import SettingsError

if TYPE_CHECKING:
    from legion.services.status._models import Issue


def repair_row[T](issues: list[Issue], run: Callable[[], T], *, details: bool = False) -> Action[T]:
    count = len({issue.item for issue in issues})
    summary = f"{count} {'thing needs' if count == 1 else 'things need'} your yes"
    messages = [Cell(issue.message, role="danger") for issue in issues] if details else []
    return Action("repair", Cell("Repair", role="hint"), run, [Cell(summary, below=messages)], enter="Repair")


class PageActions:
    def __init__(self) -> None:
        self.selected = ""
        self.message = ""

    def run(self, key: str, action: Callable[[], str | None]) -> None:
        self.selected = key
        self.message = ""
        try:
            if (next_key := action()) is not None:
                self.selected = next_key
        except (LaunchRefused, SettingsError, OSError, ValueError) as error:
            self.message = error_line(str(error)).removeprefix("Error: ")
