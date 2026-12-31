from functools import partial
from uuid import uuid4

from legion.cli._channel_options import option_rows, read_option
from legion.reports._channel_view import (
    MENU_ACTIONS,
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
    topic_label,
    command_note,
)
from legion.reports._inbox_view import guardian_names
from legion.cli._key_page import KeyPage
from legion.cli._menu_item_page import MenuItemPage
from legion.cli._page_helpers import (
    CHANNEL_REFRESH,
    PageStep,
    choose_option,
    read_name,
    row_of,
)
from legion.cli._topic_page import TopicPage
from legion.console import (
    Action,
    Cell,
    DangerBox,
    Lines,
    Section,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page, confirm_danger
from legion.host._channel_client import ChannelClient
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.post.channels import (
    CHANNEL_STATES,
    CapabilitySwitch,
    ChannelChange,
    ChannelEnds,
    ChannelOverview,
    Kind,
    Mode,
    TopicChange,
    TopicStatus,
)
from legion.services.post.letters import PostError


class ChannelPage:
    # One Post channel.

    def __init__(self, client: ChannelClient, guardians: GuardianStore, topic: TopicPage, menu: MenuItemPage, key: KeyPage, *, color: bool) -> None:
        self.client = client
        self.guardians = guardians
        self.topic = topic
        self.menu = menu
        self.key = key
        self.color = color

    def show(self, channel_id: str) -> str:
        # Return what the page before should say.
        selected = message = ""
        while True:
            page = self._page(channel_id, message)
            if not page.groups:
                return str(page.view.note)
            action = page.choose(first=False, selected=selected, reload=partial(self._page, channel_id, message), every=CHANNEL_REFRESH)
            if action is None:
                return ""
            step = action() or PageStep()
            if step.left:
                return step.message
            selected, message = step.selected or row_of(page.groups, action), step.message

    def _page(self, channel_id: str, message: str) -> Page[PageStep]:
        channel = self.client.find(channel_id)
        if channel is None:
            return Page(View([Section("Channel")], note="This channel was deleted."), color=self.color)
        title = [Cell(channel.channel.name, role="channel"), Cell(f" · {channel.provider}", role="muted")]
        return Page(View([Section(Cell(parts=title))], note=message), self._groups(channel), color=self.color)

    def _groups(self, channel: ChannelOverview) -> list[ActionGroup[PageStep]]:
        config = channel.channel
        name = Action("name", field("Name"), partial(self.rename, channel), [Cell(config.name, role="channel")], enter="Change")
        groups = [
            ActionGroup([name, Action("id", field("ID"), None, [Cell(config.id, role="muted")])], "Channel"),
            self._places(channel),
        ]
        if config.has_menu:
            groups.append(self._menu(channel))
        groups.append(self._connection(channel))
        if config.binding:
            groups.append(self._options(channel))
        if messages := failed_messages(channel):
            groups.append(ActionGroup(failed_actions(channel, messages, partial(self.topic.resend, channel.id)), "Failed messages"))
        if channel.unconfirmed:
            rows = [Action(f"entry:{entry.id}", Cell(entry_time(entry)), None, [Cell(entry_place(channel, entry))]) for entry in channel.unconfirmed]
            groups.append(ActionGroup(rows, "May have arrived"))
        if changes := failed_changes(channel):
            groups.append(ActionGroup(failed_actions(channel, changes, partial(self.topic.resend, channel.id)), "Failed changes"))
        groups.append(capability_group(config.capabilities, None if config.binding else partial(self.switch_capability, channel.id)))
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
            count = sum(topic.id is not None for topic in channel.topics)
            if count:
                label = "1 topic comes" if count == 1 else f"{count} topics come"
                rows.append(Action("resting", Cell(f"{label} back in topics mode", role="muted"), None))
            return ActionGroup(rows, "Used for")
        for entry in channel.commands:
            if entry.command and entry.command.kind == "topic_delete":
                rows.append(Action(f"deleting:{entry.topic}", Cell("Topic removal", role="muted"), None, [Cell(command_note(channel, "topic_delete", entry.topic), role="low")]))
        rows.append(Action("add", Cell("Add a topic", mark="add", role="add"), partial(self.add_topic, channel.id), enter="Add"))
        return ActionGroup(rows, "Topics")

    def _menu(self, channel: ChannelOverview) -> ActionGroup[PageStep]:
        rows = []
        for item in channel.channel.menu:
            cells = [Cell(MENU_ACTIONS[item.action]), Cell(item.description, role="muted", word_limit=True)]
            rows.append(Action(f"menu:{item.id}", field(f"/{item.command}"), partial(self.open_item, channel.id, item.id), cells, enter="Open"))
        if note := command_note(channel, "menu_update"):
            rows.append(Action("menu-waiting", field("Channel"), None, [Cell(note, role="low")]))
        rows.append(Action("add-item", Cell("Add a menu item", mark="add", role="add"), partial(self.menu.add, channel), enter="Add"))
        return ActionGroup(rows, "Menu")

    def _connection(self, channel: ChannelOverview) -> ActionGroup[PageStep]:
        state = Cell(channel.detail or CHANNEL_STATES[channel.state], role="done" if channel.state == "connected" else "low")
        counts = []
        if failed := len(failed_messages(channel)):
            counts.append(f"{failed} failed")
        if channel.unconfirmed:
            counts.append(f"{len(channel.unconfirmed)} may have arrived")
        messages = Cell(" · ".join(counts), role="low") if counts else Cell("none failed")
        rows = [Action("state", field("State"), None, [state]), Action("messages", field("Messages"), None, [messages])]
        if len(channel.channel.capabilities.modes) == 2 or channel.channel.mode not in channel.channel.capabilities.modes:
            mode = [Cell(channel.channel.mode)]
            if note := command_note(channel, "mode_update"):
                mode.append(Cell(note, role="low"))
            other: Mode = "simple" if channel.channel.mode == "topics" else "topics"
            rows.append(Action("mode", field("Mode"), partial(self.change, channel.id, ChannelChange(mode=other)), mode, enter="Switch"))
        return ActionGroup(rows, "Connection")

    def _actions(self, channel: ChannelOverview) -> ActionGroup[PageStep]:
        actions = []
        if receivers := [topic for topic in places(channel) if topic.receives_text(channel.channel, stopped=topic.stopped)]:
            one = [Cell(f"to {topic_label(channel, receivers[0])}", role="muted")] if len(receivers) == 1 else []
            actions.append(Action("test", Cell("Send a test message", role="hint"), partial(self.test, channel, receivers), one, enter="Send"))
        if not channel.channel.binding:
            actions.append(Action("new-key", Cell("Change the key", role="danger"), partial(self.change_key, channel), enter="Change"))
        actions.append(Action("delete", Cell("Delete this channel", role="danger"), partial(self.delete, channel.id), enter="Delete"))
        return ActionGroup(actions, "Actions")

    def _options(self, channel: ChannelOverview) -> ActionGroup[PageStep]:
        binding = channel.channel.binding
        assert binding is not None
        kind = next((item for item in self.client.kinds() if item.id == binding.kind), None)
        if not kind or kind.schema_error or not kind.fields:
            text = "This channel has no options." if kind and not kind.schema_error else "Channel options are unavailable."
            return ActionGroup([Action("no-options", Cell(text, role="muted"), None)])
        rows = option_rows(kind, channel.channel.options, binding.hidden_fields, partial(self.edit_option, channel, kind))
        return ActionGroup(rows, "Options", separate_rows=True)

    def edit_option(self, channel: ChannelOverview, kind: Kind, key: str) -> PageStep:
        try:
            value = read_option(kind, key, channel.channel.options.get(key, ""), color=self.color)
        except PostError as error:
            return PageStep(str(error))
        if value is None:
            return PageStep()
        message = ""

        def save() -> bool:
            nonlocal message
            try:
                message = self.client.edit_option(channel.id, key, value) or "Options saved."
            except PostError as error:
                message = str(error)
            return True

        view = View([Section(kind.fields[key].title), Lines(["", "  Checking channel options…"])])
        Page(view, color=self.color).watch(save, cancellable=False)
        return PageStep(message)

    def open_topic(self, channel_id: str, topic_id: str | None) -> PageStep:
        return PageStep(self.topic.show(channel_id, topic_id))

    def open_item(self, channel_id: str, item_id: str) -> PageStep:
        return PageStep(self.menu.show(channel_id, item_id))

    def add_topic(self, channel_id: str) -> PageStep:
        topic_id = uuid4().hex[:12]
        added = False

        def save(name: str) -> None:
            nonlocal added
            self.client.change_topic(channel_id, topic_id, TopicChange(name=name))
            added = True

        read_name("Topic name", "", save, color=self.color)
        if not added:
            return PageStep()
        return PageStep(self.topic.show(channel_id, topic_id), selected=f"topic:{topic_id}")

    def rename(self, channel: ChannelOverview) -> PageStep:
        def save(name: str) -> None:
            self.client.change(channel.id, ChannelChange(name=name))

        read_name("Channel name", channel.channel.name, save, color=self.color, verbatim=True)
        return PageStep()

    def switch_capability(self, channel_id: str, switch: CapabilitySwitch) -> PageStep:
        return self.change(channel_id, ChannelChange(capability=switch))

    def change(self, channel_id: str, change: ChannelChange) -> PageStep:
        # Change the mode or one capability, and ask first when that ends a topic.
        note = ""
        while True:
            channel = self.client.find(channel_id)
            if channel is None:
                return PageStep()
            old = channel.channel
            try:
                new = change.apply(old)
                new.validate_configuration()
                orders = frozenset(topic.id for topic in channel.topics if topic.orders)
                ends = ChannelEnds.between(old, new, channel.topics, orders)
                if ends.ids and not self._confirm_ends(channel, ends, note):
                    return PageStep()
                self.client.change(channel_id, change.model_copy(update={"ends": ends.ids}))
            except PostError as error:
                if error.code != "conflict":
                    return PageStep(str(error))
                note = str(error)  # There is more to end now, so ask about the present list.
                continue
            return PageStep()

    def _confirm_ends(self, channel: ChannelOverview, ends: ChannelEnds, note: str) -> bool:
        facts = link_facts(channel, [topic for topic in channel.topics if topic.id in ends.ids], guardian_names(self.guardians))
        if ends.stopped:
            title, last, word, label = "Stop what the channel is used for?", "Messages that still wait for it will fail.", "change", "Will stop"
            if ends.orders_ending:
                label = "Affected places"
                last += " The mode change also ends the right to give orders."
        else:
            title, last, word, label = "Switch mode and end orders?", "Open orders from these places become information.", "switch", "Orders end"
        box = DangerBox(title, {"Channel": Cell(channel.channel.name, role="channel")}, last, word, more_label=label, more_facts=facts)
        return confirm_danger(box, color=self.color, note=note)

    def test(self, channel: ChannelOverview, receivers: list[TopicStatus]) -> PageStep:
        if len(receivers) == 1:
            return self.topic.test(channel, receivers[0])
        labels = {topic.id or "": topic_label(channel, topic) for topic in receivers}
        chosen = choose_option("Send the test message to", labels, color=self.color)
        if chosen is None:
            return PageStep()
        return self.topic.test(channel, next(topic for topic in receivers if (topic.id or "") == chosen))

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

    def delete(self, channel_id: str) -> PageStep:
        note = ""
        while True:
            channel = self.client.find(channel_id)
            if channel is None:
                return PageStep("This channel was deleted.", left=True)
            used = [topic for topic in channel.topics if topic.purpose or topic.id is not None]
            box = DangerBox(
                "Delete this channel?",
                {"Channel": Cell(channel.channel.name, role="channel")},
                "This cannot be undone.",
                "delete",
                more_label="Will also be deleted",
                more_facts=link_facts(channel, used, guardian_names(self.guardians)) if used else None,
            )
            if not confirm_danger(box, color=self.color, note=note):
                return PageStep()
            try:
                warning = self.client.remove(channel_id, frozenset(topic.id for topic in used))
            except PostError as error:
                if error.code != "conflict":
                    return PageStep(str(error))
                note = str(error)
                continue
            return PageStep(warning or "Deleted the channel", left=True)
