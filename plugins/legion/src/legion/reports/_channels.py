from pathlib import Path

from legion.reports._channel_view import LEGEND, channel_rows
from legion.reports._inbox_view import guardian_names
from legion.reports._report import Reading, report_errors
from legion.console import (
    Cell,
    Lines,
    ListPiece,
    Piece,
    Section,
    View,
)
from legion.core._validate import problem_line
from legion.host._channel_client import ChannelClient
from legion.host._service_folder import ServiceFolder
from legion.services.channels._status import ChannelStatus, channel_status, channel_token_warnings
from legion.services.post.channels import ChannelOverview
from legion.services.post.letters import PostError
from legion.services.status._settings import settings_status
from legion.services.stores import Stores


class ChannelsReport:
    # The channel bindings of the settings and the own program channels of Post.

    def __init__(self, stores: Stores, command: str) -> None:
        self.command = command
        self.stores = stores

    def read(self) -> Reading[list[ChannelStatus | ChannelOverview]]:
        home: Path = self.stores.home
        with report_errors(OSError, ValueError):
            configuration = settings_status(home)
            listing = self.stores.guardians.list_guardians()
            problems = [*configuration.problems, *listing.problems.values()]
            bindings = channel_status(
                configuration.parsed_settings,
                list(listing.guardians),
                problems,
                configuration.channels,
                show_rows=configuration.settings is not None,
                guardians=self.stores.guardians,
            )
            warnings = channel_token_warnings(home, configuration.settings, configuration.tools, configuration.channels or [])
        warnings = [*(problem_line(problem) for problem in problems), *warnings]
        programs: list[ChannelOverview] = []
        # A home where the service never ran has no program channels to ask about.
        if ServiceFolder(home).path.is_dir():
            from legion.host._post_client import PostClient, post_http

            try:
                with post_http(10) as http:
                    programs = ChannelClient(PostClient(http, home)).channels()
            except PostError as error:
                warnings.append(str(error))
        return Reading([*bindings, *programs], warnings=warnings)

    def view(self, reading: Reading[list[ChannelStatus | ChannelOverview]]) -> View:
        bindings = [row for row in reading.data if isinstance(row, ChannelStatus)]
        programs = [row for row in reading.data if isinstance(row, ChannelOverview)]
        if not programs:
            if not bindings and reading.note:
                return View([])
            return View([*([Section("Channels")] if bindings else []), self._bindings(bindings)])
        pieces: list[Piece] = []
        if bindings:
            pieces.extend([Section("Channels"), self._bindings(bindings), Section("Post channels" if any(row.channel.binding for row in programs) else "Own programs")])
        else:
            pieces.append(Section("Channels"))
        rows = [row.cells for row in channel_rows(programs, guardian_names(self.stores.guardians))]
        pieces.extend([ListPiece([], rows, right_state=True), Lines(["", Cell(LEGEND, role="side")])])
        return View(pieces)

    def _bindings(self, channels: list[ChannelStatus]) -> ListPiece:
        rows = [[Cell(channel.id, role="channel"), Cell(channel.kind), Cell(channel.guardian, role="guardian"), Cell(", ".join(channel.tools) or "none")] for channel in channels]
        empty = f"No channels yet. Connect a program in legion, or add one (the Guardian must exist first): {self.command} channel add --id <id> --kind <kind> --target <chat> --guardian <guardian>"
        return ListPiece(["Channel", "Kind", "Guardian", "Supports"], rows, empty)
