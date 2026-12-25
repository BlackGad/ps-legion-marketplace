import re
from functools import partial

from legion.cli._key_page import KEY_CHANGED, KeyPage
from legion.cli._page_helpers import PageStep, row_of
from legion.cli._pair_page import PairPageFlow
from legion.cli._topic_page import TopicPage
from legion.console import (
    Action,
    Cell,
    Lines,
    Section,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page
from legion.host._channel_client import ChannelClient
from legion.host._program_data import NewProgram
from legion.reports._channel_view import (
    capability_group,
    carried_purposes,
    field,
    purpose_actions,
)
from legion.services.post.channels import (
    CHANNEL_ID,
    Capabilities,
    CapabilitySwitch,
    Kind,
    switched,
)
from legion.services.post.letters import PostError

_ID = re.compile(CHANNEL_ID)
_TITLE = "Connect a channel / "
_DELETED = "This channel was deleted."


class ConnectPage:
    def __init__(self, client: ChannelClient, key: KeyPage, topic: TopicPage, *, color: bool) -> None:
        self.client = client
        self.key = key
        self.topic = topic
        self.color = color

    def show(self) -> str:
        kinds = self.client.kinds()
        if not kinds:
            return self.identity(None)
        actions = [Action(f"skill:{kind.id}", Cell(kind.name), partial(self.identity, kind), [Cell(kind.description)]) for kind in kinds]
        actions.append(Action("own", Cell("Own program"), partial(self.identity, None), [Cell("Any program on this computer that calls Legion")]))
        choice = Page(View([Section("Connect a channel")]), [ActionGroup(actions)], color=self.color).choose(first=False)
        return (choice() or "") if choice else ""

    def identity(self, kind: Kind | None) -> str:
        self.kind = kind
        self.channel_id = ""
        self.name = ""
        self.capabilities = Capabilities(incoming=frozenset({"text", "files"}), outgoing=frozenset({"text"}), modes=frozenset({"simple"}))
        selected = "id"
        message = ""
        while True:
            title = View([Section(f"{_TITLE}{kind.name if kind else 'Own program'}")], note=Cell(message, role="danger") if message else "")
            groups = self._groups()
            action = Page(title, groups, color=self.color).choose(first=False, selected=selected)
            if action is None:
                return ""
            step = action() or PageStep()
            if step.left:
                return step.message
            selected, message = step.selected or row_of(groups, action), step.message

    def _groups(self) -> list[ActionGroup[PageStep]]:
        chosen = Cell(self.channel_id) if self.channel_id else Cell("choose one", role="muted")
        fields = [
            Action("id", field("ID"), self.ask_id, [chosen], enter="Change"),
            Action("name", field("Name"), self.ask_name, [Cell(self.name or self.channel_id, role="channel")], enter="Change"),
        ]
        if self.kind:
            hint = Action("hint", Cell("The ID stays forever. The name can be changed at any time.", role="side"), None)
            return [ActionGroup(fields), ActionGroup([hint]), ActionGroup([Action("continue", Cell("Continue", role="hint"), self.pair)], "Actions")]
        hint = Action("hint", Cell("The ID stays forever. Everything else can be changed at any time.", role="side"), None)
        return [
            ActionGroup(fields),
            ActionGroup([hint]),
            capability_group(self.capabilities, self.toggle),
            ActionGroup([Action("make", Cell("Make the key", role="hint"), self.make_key, enter="Make")], "Actions"),
        ]

    def ask_id(self) -> PageStep:
        def validate(value: str) -> None:
            if not _ID.fullmatch(value):
                raise ValueError("Use small letters, digits and -")

        view = View([Section("ID"), Lines([Cell("  Up to 128 small letters, digits and -, such as my-program. It stays forever.", role="muted")])])
        entered = Page(view, color=self.color).read(self.channel_id, prefill=True, validate=validate)
        if entered:
            self.channel_id = entered
        return PageStep(selected="name" if entered else "")

    def ask_name(self) -> PageStep:
        entered = Page(View([Section("Name")]), color=self.color).read(self.name or self.channel_id, prefill=True)
        if entered is not None:
            self.name = entered.strip()
        return PageStep()

    def toggle(self, switch: CapabilitySwitch) -> PageStep:
        self.capabilities = switched(self.capabilities, switch)
        return PageStep()

    def pair(self) -> PageStep:
        if not self.channel_id:
            return PageStep("Enter the ID first.", selected="id")
        assert self.kind
        name = self.name or self.channel_id
        try:
            if PairPageFlow(self.client, self.kind, color=self.color).show(self.channel_id, name):
                return PageStep(self.ask_purpose(self.channel_id, name, None), left=True)
        except PostError as error:
            return PageStep(str(error))
        return PageStep(left=True)

    def make_key(self) -> PageStep:
        if not self.channel_id:
            return PageStep("Enter the ID first.", selected="id")
        name = self.name or self.channel_id
        mode = "simple" if "simple" in self.capabilities.modes else "topics"
        try:
            access = self.client.add(NewProgram(id=self.channel_id, name=name, mode=mode, capabilities=self.capabilities))
        except PostError as error:
            return PageStep(str(error))
        waited = self.key.show(Cell(f"{_TITLE}Own program"), name, access)
        if not waited.connected:
            return PageStep(waited.message, left=True)
        return PageStep(self.ask_purpose(access.id, name, access.issued), left=True)

    def ask_purpose(self, channel_id: str, name: str, issued: float | None) -> str:
        channel = self.client.find(channel_id)
        if channel is None:
            return _DELETED
        title = Cell(parts=[Cell(_TITLE), Cell(name, role="channel")])
        view = View([Section(title), Lines(["", Cell("  ✓ Connected", role="done")])])
        actions = purpose_actions(carried_purposes(channel))
        choice = Page(view, [ActionGroup(actions, "What is it for?")], color=self.color).choose(first=False, back="Decide later")
        purpose = choice() if choice is not None else None
        step = self.topic.set_purpose(channel_id, None, purpose) if purpose else PageStep()
        if purpose == "follow" and not step.message:
            # Following works without a choice, so show what can narrow it.
            self.topic.show(channel_id, None)
        channel = self.client.find(channel_id)
        if channel is None:
            return _DELETED
        if channel.key_issued != issued:
            return KEY_CHANGED
        return step.message or f"Connected {name}"
