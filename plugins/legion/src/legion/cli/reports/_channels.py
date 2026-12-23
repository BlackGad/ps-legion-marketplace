from __future__ import annotations

from typing import TYPE_CHECKING

from legion.cli.reports._report import Reading
from legion.cli.reports._status import StatusReport

if TYPE_CHECKING:
    from legion.console import View
    from legion.services.status import ChannelStatus


class ChannelsReport:
    def __init__(self, status: StatusReport) -> None:
        self.status = status

    def read(self) -> Reading[list[ChannelStatus]]:
        from legion.cli._status_view import problem_count

        data = self.status.read().data
        note = f"{problem_count(data)} Run legion status to see them." if data.problems else ""
        return Reading(data.channels, note=note)

    def view(self, reading: Reading[list[ChannelStatus]]) -> View:
        from legion.cli._status_view import channel_list_piece
        from legion.console import Section, View

        if not reading.data and reading.note:
            return View([])
        return View([*([Section("Channels")] if reading.data else []), channel_list_piece(reading.data)])
