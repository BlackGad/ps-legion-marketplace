from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from typing import Literal

from legion.reports._inbox_view import guardian_name
from legion.console import Action, Cell, CellRole
from legion.console._action_group import ActionGroup
from legion.services.post.channels import (
    Capabilities,
    CapabilitySwitch,
    ChannelOverview,
    Entry,
    MenuAction,
    Topic,
    TopicCatalog,
    TopicStatus,
)
from legion.services.sessions._session import activity_text

ARROWS = {"talk": "⇄", "follow": "→", "leave": "←"}
PURPOSES = {"talk": "Talk with a Guardian", "follow": "Follow the work", "leave": "Leave messages for a repository"}
PURPOSE_HINTS = {
    "talk": ("Talk with a Guardian", "You write, a Guardian answers"),
    "follow": ("Follow the work", "Guardians tell you what happens in a repository"),
    "leave": ("Leave messages", "You write, the letters wait for a repository"),
}
MENU_ACTIONS: dict[MenuAction, str] = {"status": "Status", "limits": "Limits", "inbox": "Inbox", "message": "Message"}
LEGEND = "⇄ talk with a Guardian · → follow the work · ← leave messages"
CAPABILITY_GROUPS: tuple[tuple[str, Literal["incoming", "outgoing", "modes"], tuple[str, ...]], ...] = (
    ("To Legion", "incoming", ("text", "files", "menu")),
    ("From Legion", "outgoing", ("text", "files", "emojis")),
    ("Modes", "modes", ("simple", "topics")),
)
DELETED_TOPIC = "a deleted topic"
_LABEL_WIDTH = 14


def field(label: str) -> Cell:
    # One width, so the values of all sections of a page stand in one column.
    return Cell(label.ljust(_LABEL_WIDTH), role="column")


def topic_label(channel: ChannelOverview, topic: Topic) -> str:
    if topic.id is not None:
        return topic.name
    return "outside topics" if channel.channel.mode == "topics" else "all messages"


def places(channel: ChannelOverview) -> list[TopicStatus]:
    # The places of a channel as the owner sees them: the part outside the topics first.
    outside = next((topic for topic in channel.topics if topic.id is None), None)
    outside = outside or TopicStatus(name=channel.channel.name, stopped=False, reason=None, command_waiting=False)
    named = [topic for topic in channel.topics if topic.id is not None] if channel.channel.mode == "topics" else []
    return [outside, *named]


def can_receive(channel: ChannelOverview, topic: TopicStatus) -> bool:
    return topic.purpose in {"talk", "follow"} and not topic.stopped and "text" in channel.channel.capabilities.outgoing


def repository_text(topic: Topic) -> str:
    if topic.repositories is None:
        return "any repository"
    return ", ".join(sorted(path.name for path in topic.repositories)) or "no repository"


def guardian_text(topic: Topic, names: dict[str, str]) -> str:
    if topic.guardians is None:
        return "any Guardian"
    return ", ".join(sorted(guardian_name(name, names) for name in topic.guardians)) or "no Guardian"


def orders_cell() -> Cell:
    return Cell("◆ you can give orders", role="owner")


def target_cell(topic: TopicStatus, names: dict[str, str]) -> Cell:
    # The arrow of a purpose and who is on the other side.
    if topic.purpose is None:
        return Cell("–  not used yet", role="muted")
    parts = [Cell(f"{ARROWS[topic.purpose]}  ", role="running")]
    repository = Cell(repository_text(topic), role="id" if topic.repositories else "muted")
    guardians = Cell(guardian_text(topic, names), role="guardian" if topic.guardians else "muted")
    if topic.purpose == "talk":
        parts.append(guardians)
        if topic.repositories is not None:
            parts.extend([Cell(" · "), repository])
        if topic.orders:
            parts.extend([Cell("  "), orders_cell()])
    else:
        parts.append(repository)
        if topic.guardians is not None:
            parts.extend([Cell(" · "), guardians])
        if topic.what_to_send:
            parts.append(Cell(f"  {topic.what_to_send}", role="muted"))
    return Cell(parts=parts, word_limit=True)


def stopped_text(topic: TopicStatus) -> str:
    if not topic.stopped or topic.purpose is None:
        return ""
    if topic.guardians == frozenset():
        return "Stopped: choose a Guardian"
    if topic.repositories == frozenset():
        return "Stopped: choose a repository"
    return f"Stopped: {topic.reason}"


def _count(number: int, one: str, many: str) -> str:
    return f"{number} {one if number == 1 else many}"


def failed_messages(channel: ChannelOverview) -> list[Entry]:
    return [entry for entry in channel.failed if entry.kind == "message"]


def failed_changes(channel: ChannelOverview) -> list[Entry]:
    return [entry for entry in channel.failed if entry.kind == "command"]


def state_cell(channel: ChannelOverview) -> Cell:
    # What the owner should know first about a channel.
    if failed := failed_messages(channel):
        reason = failed[-1].failure
        return Cell(_count(len(failed), "message failed", "messages failed"), role="empty", below=[Cell(reason, role="muted")] if reason else [])
    if changes := failed_changes(channel):
        return Cell(_count(len(changes), "change failed", "changes failed"), role="empty")
    if channel.unconfirmed:
        return Cell(f"{len(channel.unconfirmed)} may have arrived", role="low")
    states: dict[str, tuple[str, CellRole]] = {
        "connected": ("Connected", "done"),
        "waiting": ("Waiting for the program", "low"),
        "expired": ("Key expired", "low"),
        "off": ("No key", "low"),
    }
    if channel.detail:
        return Cell(channel.detail, role="low")
    text, role = states[channel.state]
    return Cell(text, role=role)


def preview_cell(channels: list[ChannelOverview]) -> Cell:
    # The words beside Channels on the start page.
    connected = sum(channel.state == "connected" for channel in channels)
    failed = sum(len(failed_messages(channel)) for channel in channels)
    changes = sum(len(failed_changes(channel)) for channel in channels)
    stopped = sum(bool(stopped_text(topic)) for channel in channels for topic in places(channel))
    parts = [Cell(f"{connected} connected", role="muted")] if channels else []
    if failed:
        parts.extend([Cell(" · "), Cell(_count(failed, "message failed", "messages failed"), role="empty")])
    if changes:
        parts.extend([Cell(" · "), Cell(_count(changes, "change failed", "changes failed"), role="empty")])
    if stopped:
        parts.extend([Cell(" · "), Cell(f"{stopped} stopped", role="low")])
    return Cell(parts=parts)


@dataclass(frozen=True)
class ChannelRow:
    cells: list[Cell]
    channel: str = ""  # Empty on the blank row between two channels.
    topic: str | None = None
    is_topic: bool = False


def channel_rows(channels: list[ChannelOverview], names: dict[str, str]) -> list[ChannelRow]:
    # Each channel with its places below it.
    rows: list[ChannelRow] = []
    for channel in channels:
        if rows:
            rows.append(ChannelRow([Cell(), Cell(), Cell()]))
        name = Cell(f"■ {channel.channel.name}", role="channel")
        rows.append(ChannelRow([name, Cell(channel.provider, role="muted"), state_cell(channel)], channel.id))
        topics = places(channel)
        for index, topic in enumerate(topics):
            branch = Cell("└─ " if index == len(topics) - 1 else "├─ ", role="muted")
            label = Cell(topic_label(channel, topic), role="muted" if topic.id is None else None)
            stopped = Cell(stopped_text(topic), role="low")
            rows.append(ChannelRow([Cell(parts=[branch, label]), target_cell(topic, names), stopped], channel.id, topic.id, is_topic=True))
    return rows


def capability_group[T](capabilities: Capabilities, switch: Callable[[CapabilitySwitch], T] | None) -> ActionGroup[T]:
    # The full list, also what the channel cannot do. A row asks for the other value of what it shows.
    actions = []
    for label, group, values in CAPABILITY_GROUPS:
        marks = []
        for index, value in enumerate(values):
            held = value in getattr(capabilities, group)
            mark = Cell(f"{'✓' if held else '–'} {value}", role=None if held else "muted")
            if switch is None:
                marks.append(mark)
                continue
            run = partial(switch, CapabilitySwitch(group=group, value=value, on=not held))
            actions.append(Action(f"capability:{group}:{value}", field("" if index else label), run, [mark], enter="Change"))
        if marks:
            actions.append(Action(f"capability:{group}", field(label), None, marks))
    return ActionGroup(actions, "Capabilities")


def carried_purposes(channel: ChannelOverview) -> list[str]:
    return [purpose for purpose in PURPOSES if TopicCatalog.supports(channel.channel, purpose)]


def link_facts(channel: ChannelOverview, topics: list[TopicStatus], names: dict[str, str]) -> dict[str, Cell]:
    # Topics with what they are used for, as a red box lists them.
    links = [Cell(parts=[Cell(f"{topic_label(channel, topic):<16}"), target_cell(topic, names)]) for topic in topics]
    return {"Links": Cell(parts=[links[0]], below=links[1:])}


def entry_time(entry: Entry, now: datetime | None = None) -> str:
    return activity_text(datetime.fromtimestamp(entry.at, UTC), now, clock=True) if entry.at is not None else ""


def failure_text(entry: Entry) -> str:
    return entry.failure or "The program could not deliver it"


def entry_place(channel: ChannelOverview, entry: Entry) -> str:
    topic = next((topic for topic in places(channel) if topic.id == entry.topic), None)
    if topic is not None:
        return topic_label(channel, topic)
    return DELETED_TOPIC


def change_text(entry: Entry) -> str:
    # What a command for a program asks it to do, in the owner's words.
    assert entry.command is not None
    kind = entry.command.kind
    if kind == "mode_update":
        return f"switch to {entry.command.mode} mode"
    if kind == "menu_update":
        return "change the menu"
    if kind == "topic_delete":
        return f"delete topic {entry.command.topic}"  # The name is gone with the topic.
    words = {"topic_add": "add", "topic_update": "rename"}[kind]
    return f"{words} {entry.command.name}"


def failed_actions[T](channel: ChannelOverview, entries: list[Entry], resend: Callable[[str], T]) -> list[Action[T]]:
    # Failed messages or changes: when, where or what, why, and Send again.
    actions = []
    for entry in entries:
        what = entry_place(channel, entry) if entry.kind == "message" else change_text(entry)
        cells = [Cell(what), Cell(failure_text(entry), role="low")]
        if entry.kind == "message" and what == DELETED_TOPIC:
            actions.append(Action(f"entry:{entry.id}", Cell(entry_time(entry)), None, cells))
            continue
        cells.append(Cell("Send again", role="hint"))
        actions.append(Action(f"entry:{entry.id}", Cell(entry_time(entry)), partial(resend, entry.id), cells, enter="Send again"))
    return actions


def purpose_actions(purposes: list[str]) -> list[Action[str]]:
    actions = []
    for purpose in purposes:
        title, hint = PURPOSE_HINTS[purpose]
        actions.append(Action(purpose, Cell(f"{ARROWS[purpose]}  {title}"), partial(str, purpose), [Cell(hint, role="side")], enter="Choose"))
    return actions
