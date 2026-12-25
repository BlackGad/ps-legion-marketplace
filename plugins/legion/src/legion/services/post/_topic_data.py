import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    field_validator,
    model_validator,
)

from legion.core._home import same_path
from legion.services.post._clean_text import one_line, short_name
from legion.services.post._error import PostError
from legion.services.post._receipts import RECEIPT_SECONDS

GuardianName = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]*$")]
Mode = Literal["simple", "topics"]
Purpose = Literal["talk", "follow", "leave"]
CommandKind = Literal["mode_update", "topic_add", "topic_update", "topic_delete", "menu_update"]
ReportAction = Literal["status", "limits", "inbox"]
MenuAction = ReportAction | Literal["message"]
REPORT_ACTIONS: tuple[ReportAction, ...] = ("status", "limits", "inbox")
CLOCK_SECONDS = 60  # How far the clock of a program may differ from Legion's.
COMMAND_PATTERN = r"[a-z0-9_]{1,32}"


def orders_cutoff(allowed_at: float) -> float:
    # A message is an order only when its stated time is later than this.
    return allowed_at + CLOCK_SECONDS


def orders_count_note(allowed_at: float) -> str:
    # The first whole minute after the cutoff.
    minute = (math.floor(orders_cutoff(allowed_at) / 60) + 1) * 60
    return f"Messages written from {datetime.fromtimestamp(minute, UTC).astimezone():%H:%M} count."


class PostData(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class Capabilities(PostData):
    model_config = ConfigDict(validate_by_name=True)

    incoming: frozenset[Literal["text", "files", "menu"]] = Field(default=frozenset(), validation_alias="toLegion", serialization_alias="toLegion")
    outgoing: frozenset[Literal["text", "files", "emojis"]] = Field(default=frozenset(), validation_alias="fromLegion", serialization_alias="fromLegion")
    modes: frozenset[Mode]


class MenuItem(PostData):
    id: str = Field(min_length=1)  # Stays when the command changes. A program never sees it.
    command: str = Field(pattern=f"^{COMMAND_PATTERN}$")
    description: Annotated[str, AfterValidator(one_line), Field(min_length=1)]
    action: MenuAction = "message"
    text: str = ""  # What the owner prepared for the action "message".
    changed_at: float = 0  # When the command, action or text last changed.

    @model_validator(mode="before")
    @classmethod
    def reserved_action(cls, values: object) -> object:
        if isinstance(values, dict) and values.get("command") in REPORT_ACTIONS:
            return {**values, "action": values["command"]}
        return values


class ProgramMenuItem(PostData):
    # What a program shows of an item.

    name: str
    text: str


class Binding(PostData):
    kind: str
    title: str
    account: str
    address: str
    reference: str = Field(pattern=r"^[0-9a-f]{32}$")
    revision: str


class Channel(PostData):
    binding: Binding | None = None
    id: str = Field(pattern=r"^[a-z0-9-]+$", max_length=128)
    name: str
    capabilities: Capabilities
    mode: Mode
    writer: str | None = None
    place: str | None = None
    own_program: bool = False
    menu: list[MenuItem] = []

    @property
    def has_menu(self) -> bool:
        # Legion answers a choice in the channel, so it needs both.
        return "menu" in self.capabilities.incoming and "text" in self.capabilities.outgoing

    @property
    def shown_menu(self) -> list[ProgramMenuItem]:
        return [ProgramMenuItem(name=item.command, text=item.description) for item in self.menu] if self.has_menu else []

    def validate_configuration(self, *, check_mode: bool = True) -> None:
        if not self.capabilities.modes or not (self.capabilities.incoming or self.capabilities.outgoing):
            raise PostError("A channel needs a direction and mode")
        if check_mode and self.mode not in self.capabilities.modes:
            raise PostError("The channel cannot use that mode")

    def supports(self, purpose: str) -> bool:
        caps = self.capabilities
        if self.mode not in caps.modes:
            return False
        if purpose == "talk":
            return bool(caps.incoming and caps.outgoing)
        if purpose == "follow":
            return bool(caps.outgoing)
        return bool(caps.incoming)


class Topic(PostData):
    id: str | None = None
    name: str
    purpose: Purpose | None = None
    guardians: frozenset[GuardianName] | None = None
    repositories: frozenset[Path] | None = None
    what_to_send: str | None = None
    what_comes_in: str | None = None

    def allows(self, guardian: str, repository: Path | None) -> bool:
        return (self.guardians is None or guardian in self.guardians) and (self.repositories is None or (repository is not None and any(same_path(repository, path) for path in self.repositories)))

    def validate_purpose(self) -> None:
        guardians = self.guardians
        repositories = self.repositories
        if self.purpose == "talk" and (guardians is None or len(guardians) > 1 or (repositories is not None and len(repositories) > 1) or self.what_to_send or self.what_comes_in):
            raise PostError("A talk topic needs one Guardian and any or one repository")
        if self.purpose == "follow" and self.what_comes_in:
            raise PostError("A follow topic cannot take messages in")
        if self.purpose == "leave" and (guardians is not None or repositories is None or len(repositories) > 1 or self.what_to_send):
            raise PostError("A repository topic needs one repository")


class OrderConsent(PostData):
    # The yes of the owner, for the topic as this revision showed it.

    revision: str


class OrderAnswer(PostData):
    allowed: bool
    answer: str | None = None  # What to do when the action is not allowed.


class TopicRef(PostData):
    channel: str
    id: str | None
    name: Annotated[str, AfterValidator(short_name)]


class SkippedTopic(TopicRef):
    reason: str


class FilterText(PostData):
    id: str
    text: Annotated[str, AfterValidator(one_line)]


class Filters(PostData):
    texts: list[FilterText]
    failed: int = 0
    unconfirmed: int = 0
    # Last, so a list read in pages gives its version at the end.
    version: str


class FailedEmoji(PostData):
    letter_id: str | None  # None when the letter is gone.
    emoji: str
    reason: str | None


class Message(PostData):
    id: str = Field(min_length=1, max_length=256)
    repository: Path | None = None
    version: str | None = None
    text_ids: frozenset[str] = frozenset()
    reply_to: str | None = None

    @model_validator(mode="after")
    def version_for_news(self) -> "Message":
        if self.reply_to is None and self.version is None:
            raise ValueError("A new topic message needs the list version")
        return self


class ReceiptFields(PostData):
    message_id: str
    status: Literal["accepted", "nobody", "current", "no_way_back"]
    topics: list[TopicRef] = Field(default_factory=list)
    skipped: list[SkippedTopic] = Field(default_factory=list)
    answer: str | None = None
    failed: int = 0
    unconfirmed: int = 0


class SendReceipt(ReceiptFields):
    current: Filters | None = None


class OutsideMessage(PostData):
    id: str = Field(min_length=1, max_length=256)
    topic: str | None = None
    writer: str | None = None
    sender: str | None = None
    forwarded: bool = False
    place: str | None = None
    written_at: FiniteFloat
    answers: str | None = None
    menu: str | None = None  # The command that was chosen from the menu.

    @field_validator("sender")
    @classmethod
    def unknown_writer(cls, value: str | None) -> str:
        # Only an omitted sender keeps the default None.
        return value or ""

    @property
    def own_word(self) -> bool:
        # Only the owner writes without a sender. A blank name is somebody whose name is unknown.
        return not self.forwarded and self.sender is None


class OutsideReceipt(PostData):
    status: Literal["accepted", "dropped", "changed", "unread"]
    letter_id: str | None = None
    answer: str | None = None
    action: ReportAction | None = Field(default=None, exclude=True)  # What Legion now has to answer in that place.
    epoch: str | None = Field(default=None, exclude=True)  # The topic of that place as it was asked.


class Command(PostData):
    kind: CommandKind
    topic: str | None = None
    name: str | None = None
    mode: Mode | None = None
    items: list[ProgramMenuItem] | None = None


class Result(PostData):
    status: Literal["done", "arrived", "retry", "unconfirmed", "failed"]
    message_ids: list[str] = Field(default_factory=list)
    retry_at: FiniteFloat | None = None
    topic_id: str | None = None
    reason: Literal["unavailable", "unsupported", "too_large", "rejected"] | None = None


class Entry(PostData):
    id: str
    topic: str | None
    provider_topic: str | None = None
    sender_session: str | None = None
    kind: Literal["message", "command", "reaction"]
    command: Command | None = None
    message: str | None = None  # The program's own ID of the message that gets the emoji.
    emoji: str | None = None
    result: Result | None = None
    failure: str | None = None
    at: float | None = None  # When delivery ended.


class Ends(PostData):
    ends: frozenset[str | None]  # The topics that the owner agreed to delete with the channel.


@dataclass(frozen=True)
class ChannelEnds:
    # The topics that a change of a channel deletes or stops.

    deleted: list[Topic]
    stopped: list[Topic]

    @property
    def ids(self) -> frozenset[str | None]:
        return frozenset(topic.id for topic in [*self.deleted, *self.stopped])

    @classmethod
    def between(cls, old: Channel, new: Channel, topics: Sequence[Topic]) -> "ChannelEnds":
        deleted = [topic for topic in topics if topic.id is not None] if old.mode != "simple" and new.mode == "simple" else []
        stopped = [topic for topic in topics if (new.mode == "topics" or topic.id is None) and topic.purpose and old.supports(topic.purpose) and not new.supports(topic.purpose)]
        return cls(deleted, stopped)


@dataclass(frozen=True)
class ReadyEntry:
    id: str
    due: float


@dataclass(frozen=True)
class Addresses:
    guardians: dict[str, bool | None]
    repositories: frozenset[Path]
    revisions: frozenset[str]


class TopicStatus(Topic):
    stopped: bool
    reason: str | None
    command_waiting: bool
    orders: bool = False  # The owner can give orders here.
    orders_at: float | None = None  # When the owner allowed it.
    revision: str = ""  # Changes with anything that the owner is shown before allowing orders.


@dataclass(frozen=True)
class SavedTopic:
    channel: Channel
    topic: Topic
    revision: str
    epoch: str
    changed_at: float
    text_id: str | None
    last_session: str | None
    established: bool
    provider_id: str | None
    orders_id: str | None  # The right to give orders, when the owner allowed it.
    orders_at: float | None

    def order_right(self, seen: str | None, stated: float, arrived: float, menu_changed: float) -> str | None:
        # The right that the owner's word is an order under, only when it was surely written under it.
        # `seen` is the right when the message began to arrive. Clocks differ, so a stated time counts
        # earlier by the difference allowed. A time further ahead than that tells nothing.
        if self.orders_id is None or self.orders_at is None or self.orders_id != seen or stated > arrived + CLOCK_SECONDS:
            return None
        sent = min(stated, arrived)
        surely_new = sent > orders_cutoff(self.orders_at) and sent - CLOCK_SECONDS > max(menu_changed, arrived - RECEIPT_SECONDS)
        return self.orders_id if surely_new else None

    @property
    def ref(self) -> TopicRef:
        return TopicRef(channel=self.channel.id, id=self.topic.id, name=self.topic.name)

    @property
    def active(self) -> bool:
        return self.stopped_reason is None

    @property
    def stopped_reason(self) -> str | None:
        topic = self.topic
        if topic.purpose is None:
            return "Nobody reads this topic"
        if not self.channel.supports(topic.purpose):
            return self._switch_on(topic.purpose)
        if topic.guardians == frozenset():
            return "This topic needs a Guardian"
        if topic.repositories == frozenset():
            return "This topic needs a repository"
        return None

    def _switch_on(self, purpose: str) -> str:
        # What the owner has to switch on for the channel to carry the purpose again.
        channel = self.channel
        caps = channel.capabilities
        if channel.binding:
            return "Choose a supported mode" if channel.mode not in caps.modes else "The skill cannot carry this purpose"
        if channel.mode not in caps.modes:
            return f"Switch on the {channel.mode} mode"
        directions = []
        if purpose in {"talk", "leave"} and not caps.incoming:
            directions.append("To Legion")
        if purpose in {"talk", "follow"} and not caps.outgoing:
            directions.append("From Legion")
        return f"Switch on something under {' and '.join(directions)}"

    def usable(self, addresses: Addresses, guardian: str | None = None, repository: Path | None = None) -> bool:
        topic = self.topic
        return (topic.guardians is None or any(addresses.guardians.get(name) and (guardian is None or name == guardian) for name in topic.guardians)) and (
            topic.repositories is None or any(path in addresses.repositories and (repository is None or same_path(path, repository)) for path in topic.repositories)
        )
