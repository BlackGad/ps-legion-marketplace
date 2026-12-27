from functools import partial

from legion.cli._channel_options import option_rows, read_option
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
from legion.console._list_piece import ListPiece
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
    Capabilities,
    CapabilitySwitch,
    Kind,
    switched,
)
from legion.services.post.letters import PostError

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
        self.name = ""
        self.values: dict[str, str] = {}
        self.title = _TITLE + (kind.name if kind else "Own program")
        if kind and kind.schema_error:
            return kind.schema_error
        self.capabilities = Capabilities(incoming=frozenset({"text", "files"}), outgoing=frozenset({"text"}), modes=frozenset({"simple"}))
        selected = "name"
        message = ""
        try:
            while True:
                title = View([Section(self.title)], note=Cell(message, role="danger") if message else "")
                groups = self._groups()
                action = Page(title, groups, color=self.color).choose(first=False, selected=selected)
                if action is None:
                    return ""
                step = action() or PageStep()
                if step.left:
                    return step.message
                selected, message = step.selected or row_of(groups, action), step.message
        finally:
            self.values.clear()

    def _groups(self) -> list[ActionGroup[PageStep]]:
        fields = ActionGroup(self.fields(), separate_rows=True)
        connect = ActionGroup([Action("connect", Cell("Connect", role="hint"), self.connect)], "Actions")
        if self.kind:
            return [fields, connect]
        return [fields, capability_group(self.capabilities, self.toggle), connect]

    def fields(self) -> list[Action[PageStep]]:
        name = Cell(self.name or "required", role="channel" if self.name else "muted", below=[Cell("How this channel is shown in Legion", role="muted")], wrap_below=True)
        rows = [Action("name", field("Name"), self.ask_name, [name], enter="Change")]
        if self.kind:
            rows.extend(option_rows(self.kind, self.values, {key for key, value in self.values.items() if value}, self.edit))
        return rows

    def edit(self, key: str) -> PageStep:
        assert self.kind is not None
        try:
            value = read_option(self.kind, key, self.values.get(key, ""), color=self.color)
        except PostError as error:
            return PageStep(str(error))
        if value is not None:
            self.values[key] = value
        return PageStep()

    def ask_name(self) -> PageStep:
        def validate(value: str) -> None:
            if not value.strip():
                raise ValueError("Enter a name")

        entered = Page(View([Section("Name")]), color=self.color).read(self.name, prefill=True, validate=validate)
        if entered is not None:
            self.name = entered
        return PageStep()

    def toggle(self, switch: CapabilitySwitch) -> PageStep:
        self.capabilities = switched(self.capabilities, switch)
        return PageStep()

    def connect(self) -> PageStep:
        if not self.name:
            return PageStep("Enter Name", selected="name")
        if self.kind is None:
            return self.make_key()
        for key in self.kind.required:
            if not self.values.get(key):
                return PageStep(f"Enter {self.kind.fields[key].title}", selected=f"option:{key}")
        rows = [[Cell(parts=[Cell("  "), action.label]), *action.cells] for action in self.fields()]
        view = View([Section(self.title), ListPiece([], rows, separate_rows=True)])
        try:
            paired = PairPageFlow(self.client, self.kind, color=self.color).show(view, self.values, name=self.name)
            if paired:
                assert paired.id is not None
                return PageStep(self.ask_purpose(paired.id, self.name, None), left=True)
        except PostError as error:
            return PageStep(str(error))
        return PageStep()

    def make_key(self) -> PageStep:
        mode = "simple" if "simple" in self.capabilities.modes else "topics"
        try:
            access = self.client.add(NewProgram(name=self.name, mode=mode, capabilities=self.capabilities))
        except PostError as error:
            return PageStep(str(error))
        waited = self.key.show(Cell(f"{_TITLE}Own program"), self.name, access)
        if not waited.connected:
            return PageStep(waited.message, left=True)
        return PageStep(self.ask_purpose(access.id, self.name, access.issued), left=True)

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
