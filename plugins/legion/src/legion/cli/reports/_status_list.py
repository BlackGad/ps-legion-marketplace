from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from legion.cli.reports._report import Reading

if TYPE_CHECKING:
    from legion.cli.reports._status import StatusReport
    from legion.console import ListPiece, View
    from legion.services.status import StatusReport as StatusData
    from pydantic import BaseModel


class StatusListReport[T: BaseModel]:
    def __init__(self, status: StatusReport, title: str, rows: Callable[[StatusData], list[T]], piece: Callable[[list[T]], ListPiece]) -> None:
        self.status = status
        self.title = title
        self.rows = rows
        self.piece = piece

    def read(self) -> Reading[list[T]]:
        from legion.cli._status_view import problem_count

        data = self.status.read().data
        note = f"{problem_count(data)} Run legion status to see them." if data.problems else ""
        return Reading(self.rows(data), note=note)

    def view(self, reading: Reading[list[T]]) -> View:
        from legion.console import Section, View

        if not reading.data and reading.note:
            return View([])
        return View([*([Section(self.title)] if reading.data else []), self.piece(reading.data)])
