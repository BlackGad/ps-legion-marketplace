from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from legion.core._settings_models import Agent


class OverseerError(Exception):
    def __init__(self, message: str, *, accounts: Sequence[Agent] | None = None, last: str | None = None) -> None:
        super().__init__(message)
        self.accounts = accounts
        self.last = last
