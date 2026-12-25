from collections.abc import Callable
from functools import partial

from legion.cli._channel_page import ChannelPage
from legion.reports._channel_view import LEGEND, ChannelRow, channel_rows
from legion.cli._connect_page import ConnectPage
from legion.reports._inbox_view import guardian_names
from legion.cli._page_helpers import row_of, show_problem
from legion.cli._topic_page import TopicPage
from legion.console import (
    Action,
    Cell,
    Section,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page
from legion.host._channel_client import ChannelClient
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.post.letters import PostError


class ChannelsPage:
    # Every own program channel with its topics.

    def __init__(
        self,
        client: ChannelClient,
        guardians: GuardianStore,
        channel: ChannelPage,
        topic: TopicPage,
        connect: ConnectPage,
        other_channels: Callable[[], str],
        *,
        color: bool,
    ) -> None:
        self.client = client
        self.guardians = guardians
        self.channel = channel
        self.topic = topic
        self.connect = connect
        self.other_channels = other_channels  # How to manage the channels this page does not show.
        self.color = color

    def show(self) -> None:
        selected = message = ""
        while True:
            note = self.other_channels()
            try:
                channels = self.client.channels()
            except PostError as error:
                show_problem("Channels", "\n".join(filter(None, [str(error), note])), color=self.color)
                return
            rows = channel_rows(channels, guardian_names(self.guardians))
            actions = [self._action(index, row) for index, row in enumerate(rows)]
            groups = [ActionGroup(actions, empty="No own programs are connected yet.", right_state=True)]
            if channels:
                groups.append(ActionGroup([Action("legend", Cell(LEGEND, role="side"), None)]))
            groups.append(ActionGroup([Action("connect", Cell("Connect a channel", mark="add", role="add"), self.connect.show, enter="Connect")]))
            if note:
                groups.append(ActionGroup([Action("other", Cell(note, role="side"), None)]))
            action = Page(View([Section("Channels")], note=message), groups, color=self.color).choose(first=False, selected=selected)
            if action is None:
                return
            try:
                message = action() or ""
            except PostError as error:
                # A channel that is gone or a service that stopped: the list reads again and shows which.
                message = str(error)
            selected = row_of(groups, action)

    def _action(self, index: int, row: ChannelRow) -> Action[str]:
        label, *cells = row.cells
        if not row.channel:
            return Action(f"gap:{index}", label, None, cells)
        if row.is_topic:
            return Action(f"topic:{row.channel}:{row.topic or ''}", label, partial(self.topic.show, row.channel, row.topic), cells, enter="Open")
        return Action(f"channel:{row.channel}", label, partial(self.channel.show, row.channel), cells, enter="Open")
