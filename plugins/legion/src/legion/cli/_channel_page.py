from functools import partial
from uuid import uuid4

from legion.cli._channel_view import (
    can_receive,
    capability_group,
    failed_actions,
    failed_changes,
    failed_messages,
    entry_place,
    entry_time,
    field,
    link_facts,
    places,
    stopped_text,
    target_cell,
    toggled,
    topic_label,
)
from legion.cli._inbox_view import guardian_names
from legion.cli._key_page import KeyPage
from legion.cli._page_helpers import (
    PageStep,
    attempt,
    row_of,
    show_problem,
)
from legion.cli._topic_page import TopicPage, sent_message
from legion.console import (
    Action,
    Cell,
    DangerBox,
    Section,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page, confirm_danger
from legion.host._channel_client import ChannelClient
from legion.host._program_data import ProgramSettings
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.post import (
    Capabilities,
    ChannelOverview,
    Mode,
    PostError,
    Topic,
    TopicCatalog,
)

_KEY_STATES = {"connected": "works", "waiting": "waiting for the program", "expired": "expired, change the key", "off": "no key"}


class ChannelPage:
    # One own program channel.

    def __init__(self, client: ChannelClient, guardians: GuardianStore, topic: TopicPage, key: KeyPage, *, color: bool) -> None:
        self.client = client
        self.guardians = guardians
        self.topic = topic
        self.key = key
        self.color = color

    def show(self, channel_id: str) -> str:
        # Return what the page before should say.
        selected = message = ""
        while True:
            try:
                channel = self.client.find(channel_id)
            except PostError as error:
                show_problem("Channels", str(error), color=self.color)
                return ""
            if channel is None:
                return "This channel was deleted."
            title = [Cell(channel.channel.name, role="channel"), Cell(" · Own program", role="muted")]
            groups = self._groups(channel)
            page = Page(View([Section(Cell(parts=title))], note=message), groups, color=self.color)
            action = page.choose(first=False, selected=selected)
            if action is None:
                return ""
            step = action() or PageStep()
            if step.left:
                return step.message
            selected, message = step.selected or row_of(groups, action), step.message

    def _groups(self, channel: ChannelOverview) -> list[ActionGroup[PageStep]]:
        config = channel.channel
        name = Action("name", field("Name"), partial(self.rename, channel), [Cell(config.name, role="channel")], enter="Change")
        groups = [
            ActionGroup([name, Action("id", field("ID"), None, [Cell(config.id, role="muted")])], "Channel"),
            self._places(channel),
            self._connection(channel),
        ]
        if messages := failed_messages(channel):
            groups.append(ActionGroup(failed_actions(channel, messages, partial(self.resend, channel.id)), "Failed messages"))
        if channel.unconfirmed:
            rows = [Action(f"entry:{entry.id}", Cell(entry_time(entry)), None, [Cell(entry_place(channel, entry))]) for entry in channel.unconfirmed]
            groups.append(ActionGroup(rows, "May have arrived"))
        if changes := failed_changes(channel):
            groups.append(ActionGroup(failed_actions(channel, changes, partial(self.resend, channel.id)), "Failed changes"))
        groups.append(capability_group(config.capabilities, partial(self.toggle, channel.id)))
        groups.append(self._actions(channel))
        return groups

    def _places(self, channel: ChannelOverview) -> ActionGroup[PageStep]:
        names = guardian_names(self.guardians)
        rows = []
        for topic in places(channel):
            label = Cell(topic_label(channel, topic).ljust(14), role="muted" if topic.id is None else None)
            cells = [target_cell(topic, names), Cell(stopped_text(topic), role="low")]
            rows.append(Action(f"topic:{topic.id or ''}", label, partial(self.open_topic, channel.id, topic.id), cells, enter="Open"))
        if channel.channel.mode != "topics":
            return ActionGroup(rows, "Used for")
        rows.append(Action("add", Cell("Add a topic", mark="add", role="add"), partial(self.add_topic, channel.id), enter="Add"))
        return ActionGroup(rows, "Topics")

    def _connection(self, channel: ChannelOverview) -> ActionGroup[PageStep]:
        state = channel.state
        key = Cell(_KEY_STATES[state], role="done" if state == "connected" else "low")
        counts = []
        if failed := len(failed_messages(channel)):
            counts.append(f"{failed} failed")
        if channel.unconfirmed:
            counts.append(f"{len(channel.unconfirmed)} may have arrived")
        messages = Cell(" · ".join(counts), role="low") if counts else Cell("none failed")
        mode = [Cell(channel.channel.mode)]
        if any(entry.command is not None and entry.command.kind == "mode_update" for entry in channel.commands):
            mode.append(Cell("waiting for the channel", role="low"))
        both = len(channel.channel.capabilities.modes) == 2
        other: Mode = "simple" if channel.channel.mode == "topics" else "topics"
        switch = partial(self.change, channel.id, mode=other) if both else None
        return ActionGroup(
            [
                Action("key", field("Key"), None, [key]),
                Action("messages", field("Messages"), None, [messages]),
                Action("mode", field("Mode"), switch, mode, enter="Switch"),
            ],
            "Connection",
        )

    def _actions(self, channel: ChannelOverview) -> ActionGroup[PageStep]:
        actions = []
        receivers = [topic.id for topic in places(channel) if can_receive(channel, topic)]
        if receivers:
            actions.append(Action("test", Cell("Send a test message", role="hint"), partial(self.test, channel, receivers), enter="Send"))
        actions.append(Action("new-key", Cell("Change the key", role="danger"), partial(self.change_key, channel), enter="Change"))
        actions.append(Action("delete", Cell("Delete this channel", role="danger"), partial(self.delete, channel), enter="Delete"))
        return ActionGroup(actions, "Actions")

    def open_topic(self, channel_id: str, topic_id: str | None) -> PageStep:
        return PageStep(self.topic.show(channel_id, topic_id))

    def add_topic(self, channel_id: str) -> PageStep:
        name = self.topic.ask_name()
        if not name:
            return PageStep()
        topic = Topic(id=uuid4().hex[:12], name=name)
        if message := attempt(partial(self.client.save_topic, channel_id, topic)):
            return PageStep(message)
        return PageStep(self.topic.show(channel_id, topic.id), selected=f"topic:{topic.id}")

    def rename(self, channel: ChannelOverview) -> PageStep:
        def validate(value: str) -> None:
            if not value.strip():
                raise ValueError("Enter a name")

        name = Page(View([Section("Channel name")]), color=self.color).read(channel.channel.name, prefill=True, validate=validate)
        if not name:
            return PageStep()
        return PageStep(attempt(partial(self.client.change, channel.id, ProgramSettings(name=name.strip()))))

    def toggle(self, channel_id: str, group: str, value: str) -> PageStep:
        return self.change(channel_id, capability=(group, value))

    def change(self, channel_id: str, *, mode: Mode | None = None, capability: tuple[str, str] | None = None) -> PageStep:
        # Change the mode or one capability, and ask first when that ends a topic.
        channel = self.client.find(channel_id)
        if channel is None:
            return PageStep()
        old = channel.channel
        capabilities = toggled(old.capabilities, *capability) if capability else old.capabilities
        wanted: Mode = mode or old.mode
        if capabilities.modes and wanted not in capabilities.modes:
            wanted = "topics" if wanted == "simple" else "simple"
        new = old.model_copy(update={"capabilities": capabilities, "mode": wanted})
        try:
            TopicCatalog.validate_channel(new)
        except PostError as error:
            return PageStep(str(error))
        if not self._confirm_ends(channel, capabilities, wanted):
            return PageStep()
        done = f"The channel is now in {wanted} mode" if wanted != old.mode else ""
        return PageStep(attempt(partial(self.client.change, channel_id, ProgramSettings(mode=wanted, capabilities=capabilities)), done))

    def _confirm_ends(self, channel: ChannelOverview, capabilities: Capabilities, mode: Mode) -> bool:
        old = channel.channel
        new = old.model_copy(update={"capabilities": capabilities, "mode": mode})
        names = guardian_names(self.guardians)
        fact = {"Channel": Cell(old.name, role="channel")}
        named = [topic for topic in channel.topics if topic.id is not None]
        if old.mode != "simple" and mode == "simple" and named:
            box = DangerBox(
                "Switch to simple mode?",
                fact,
                "Switching back does not restore them.",
                "switch",
                more_label="Will be deleted",
                more_facts=link_facts(channel, named, names),
            )
            if not confirm_danger(box, color=self.color):
                return False
        stopping = [
            topic
            for topic in channel.topics
            if (mode == "topics" or topic.id is None) and topic.purpose and TopicCatalog.supports(old, topic.purpose) and not TopicCatalog.supports(new, topic.purpose)
        ]
        if not stopping:
            return True
        box = DangerBox(
            "Stop what the channel is used for?",
            fact,
            "Messages that still wait for it will fail.",
            "change",
            more_label="Will stop",
            more_facts=link_facts(channel, stopping, names),
        )
        return confirm_danger(box, color=self.color)

    def resend(self, channel_id: str, entry: str) -> PageStep:
        return PageStep(attempt(partial(self.client.resend, channel_id, entry), "Sent again"))

    def test(self, channel: ChannelOverview, topics: list[str | None]) -> PageStep:
        return PageStep(attempt(partial(self.client.send_test, channel.id, topics), sent_message(channel)))

    def change_key(self, channel: ChannelOverview) -> PageStep:
        box = DangerBox(
            "Change the key?",
            {"Channel": Cell(channel.channel.name, role="channel")},
            "The old key stops working at once. The channel is off until the new key is in place.",
            "change the key",
        )
        if not confirm_danger(box, color=self.color):
            return PageStep()
        try:
            access = self.client.replace_key(channel.id)
        except PostError as error:
            return PageStep(str(error))
        title = Cell(parts=[Cell(channel.channel.name, role="channel"), Cell(" / New key")])
        waited = self.key.show(title, channel.channel.name, access)
        return PageStep("Connected" if waited.connected else waited.message)

    def delete(self, channel: ChannelOverview) -> PageStep:
        names = guardian_names(self.guardians)
        used = [topic for topic in places(channel) if topic.purpose or topic.id is not None]
        box = DangerBox(
            "Delete this channel?",
            {"Channel": Cell(channel.channel.name, role="channel")},
            "This cannot be undone.",
            "delete",
            more_label="Will also be deleted",
            more_facts=link_facts(channel, used, names) or None,
        )
        if not confirm_danger(box, color=self.color):
            return PageStep()
        message = attempt(partial(self.client.remove, channel.id))
        return PageStep(message or "Deleted the channel", left=not message)
