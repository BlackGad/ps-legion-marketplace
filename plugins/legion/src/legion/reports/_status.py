from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from legion.reports._report import Reading
from legion.core._generated import legion_hint
from legion.services.stores import Stores

if TYPE_CHECKING:
    from legion.console import View
    from legion.services.status._models import StatusReport as StatusData


class StatusReport:
    def __init__(self, stores: Stores, command: str | None = None, *, chat: bool = False, progress: Callable[[str], None] | None = None) -> None:
        self.stores = stores
        self.command = command or legion_hint(stores.home)
        self.chat = chat  # A chat gets no paths, commands to type or technical errors.
        self.progress = progress

    def read(self) -> Reading[StatusData]:
        from legion.host._host_client import read_service
        from legion.services.status import status

        return Reading(status(self.stores, read_service, command=self.command, progress=self.progress))

    def view(self, reading: Reading[StatusData]) -> View:
        from legion.reports._status_view import status_view

        return status_view(reading.data, legion=self.command, chat=self.chat)
