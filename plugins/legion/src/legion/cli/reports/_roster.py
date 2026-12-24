from collections.abc import Callable

from pydantic import BaseModel

from legion.cli.reports._report import Reading
from legion.console import ListPiece, Section, View


class RosterReport[T: BaseModel]:
    def __init__(self, title: str, read: Callable[[], Reading[list[T]]], piece: Callable[[list[T]], ListPiece]) -> None:
        self.title = title
        self.read = read
        self.piece = piece

    def view(self, reading: Reading[list[T]]) -> View:
        if not reading.data and reading.note:
            return View([])
        return View([*([Section(self.title)] if reading.data else []), self.piece(reading.data)])
