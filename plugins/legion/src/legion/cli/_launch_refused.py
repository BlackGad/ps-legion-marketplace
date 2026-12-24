from collections.abc import Sequence

from click import ClickException

from legion.core._settings_models import Agent


class LaunchRefused(ClickException):
    def __init__(self, message: str, *, accounts: Sequence[Agent] | None = None) -> None:
        super().__init__(message)
        self.accounts = accounts
