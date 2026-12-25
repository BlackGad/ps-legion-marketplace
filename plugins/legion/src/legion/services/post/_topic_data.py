import math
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


class SizeLimit(PostData):
    channel: str
    max_bytes: int


class Filters(PostData):
    texts: list[FilterText]
    failed: int = 0
    unconfirmed: int = 0
    size_limits: list[SizeLimit] = []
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
    size_limits: list[SizeLimit] = []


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
    max_bytes: int | None = Field(default=None, gt=0)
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


@dataclass(frozen=True)
class ReadyEntry:
    id: str
    due: float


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
