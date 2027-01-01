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
from legion.services.post._mailbox import GuardianName

Mode = Literal["simple", "topics"]
ToLegion = Literal["text", "files", "menu", "emojis"]
FromLegion = Literal["text", "files", "emojis"]
Purpose = Literal["talk", "follow", "leave"]
CommandKind = Literal["mode_update", "topic_add", "topic_update", "topic_delete", "menu_update"]
ReportAction = Literal["status", "limits", "inbox", "dashboard"]
MenuAction = ReportAction | Literal["message"]
REPORT_ACTIONS: tuple[ReportAction, ...] = ("status", "limits", "inbox", "dashboard")
DASHBOARD_MENU_TEXT = "Open the dashboard"
CLOCK_SECONDS = 60  # How far the clock of a program may differ from Legion's.
COMMAND_PATTERN = r"[a-z0-9_]{1,32}"
CHANNEL_ID_LIMIT = 128
CHANNEL_ID = rf"[a-z0-9-]{{1,{CHANNEL_ID_LIMIT}}}"
ChannelId = Annotated[str, Field(pattern=rf"^{CHANNEL_ID}$")]
ChannelName = Annotated[str, Field(pattern=r"\S")]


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

    incoming: frozenset[ToLegion] = Field(default=frozenset(), validation_alias="toLegion", serialization_alias="toLegion")
    outgoing: frozenset[FromLegion] = Field(default=frozenset(), validation_alias="fromLegion", serialization_alias="fromLegion")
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
    reference: str | None = Field(pattern=r"^[0-9a-f]{32}$")
    revision: str
    hidden_fields: frozenset[str]


class Channel(PostData):
    binding: Binding | None = None
    id: ChannelId
    name: str
    capabilities: Capabilities
    mode: Mode
    writer: str | None = None
    place: str | None = None
    options: dict[str, str] = Field(default_factory=dict)
    own_program: bool = False
    menu: list[MenuItem] = []

    @property
    def has_menu(self) -> bool:
        # Legion answers a choice in the channel, so it needs both.
        return "menu" in self.capabilities.incoming and "text" in self.capabilities.outgoing

    @property
    def shown_menu(self) -> list[ProgramMenuItem]:
        if not self.has_menu:
            return []
        items = [ProgramMenuItem(name=item.command, text=item.description) for item in self.menu]
        if not any(item.name == "dashboard" for item in items):
            items.append(ProgramMenuItem(name="dashboard", text=DASHBOARD_MENU_TEXT))
        return items

    def validate_configuration(self) -> None:
        if not self.capabilities.modes or not (self.capabilities.incoming or self.capabilities.outgoing):
            raise PostError("A channel needs a direction and mode")
        if self.mode not in self.capabilities.modes:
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

    def receives_text(self, channel: Channel, *, stopped: bool) -> bool:
        return self.purpose in {"talk", "follow"} and not stopped and "text" in channel.capabilities.outgoing

    @property
    def missing_address(self) -> Literal["Guardian", "repository"] | None:
        if self.guardians == frozenset():
            return "Guardian"
        return "repository" if self.repositories == frozenset() else None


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
    channel_kind: str | None = Field(default=None, exclude_if=lambda value: value is None)


class FailedMessage(PostData):
    channel: str
    preview: str
    reason: str | None


class Filters(PostData):
    texts: list[FilterText]
    earlier_failed: int = 0
    earlier_unconfirmed: int = 0
    failures: list[FailedMessage] | None = Field(default=None, exclude_if=lambda value: value is None)
    # Last, so a list read in pages gives its version at the end.
    version: str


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
    earlier_failed: int = 0
    earlier_unconfirmed: int = 0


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
    edits: str | None = Field(default=None, min_length=1, max_length=256, exclude_if=lambda value: value is None)
    informational: bool = Field(default=False, exclude_if=lambda value: not value)
    menu: str | None = None  # The command that was chosen from the menu.

    @field_validator("sender")
    @classmethod
    def unknown_writer(cls, value: str | None) -> str:
        # Only an omitted sender keeps the default None.
        return value or ""

    @property
    def own_word(self) -> bool:
        # Only the owner writes without a sender. A blank name is somebody whose name is unknown.
        return not self.informational and not self.forwarded and self.sender is None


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
    message: str | None = None  # The program's ID of the message that gets the reply or emoji.
    emoji: str | None = None
    result: Result | None = None
    failure: str | None = None
    at: float | None = None  # When delivery ended.


class Ends(PostData):
    ends: frozenset[str | None]  # The topics that the owner agreed to delete with the channel.


@dataclass(frozen=True)
class ChannelEnds:
    # Places that stop or lose their right to orders with a channel change.

    stopped: list[Topic]
    orders_ending: frozenset[str | None]

    @property
    def ids(self) -> frozenset[str | None]:
        return frozenset(topic.id for topic in self.stopped) | self.orders_ending

    @classmethod
    def between(cls, old: Channel, new: Channel, topics: Sequence[Topic], orders: frozenset[str | None]) -> "ChannelEnds":
        stopped = [topic for topic in topics if (new.mode == "topics" or topic.id is None) and topic.purpose and old.supports(topic.purpose) and not new.supports(topic.purpose)]
        ending = frozenset(topic_id for topic_id in orders if topic_id is None or new.mode == "simple") if old.mode != new.mode else frozenset()
        return cls(stopped, ending)


@dataclass(frozen=True)
class ReadyEntry:
    id: str
    due: float


class TopicStatus(Topic):
    stopped: bool
    reason: str | None
    orders: bool = False  # The owner can give orders here.
    orders_at: float | None = None  # When the owner allowed it.
    revision: str = ""  # Changes with anything that the owner is shown before allowing orders.
