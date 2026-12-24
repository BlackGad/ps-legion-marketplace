from collections.abc import Callable

from legion.cli._launch_refused import LaunchRefused
from legion.core._output import error_line
from legion.core._settings_io import SettingsError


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
