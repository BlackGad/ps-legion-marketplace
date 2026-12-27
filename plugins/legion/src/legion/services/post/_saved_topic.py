from dataclasses import dataclass
from pathlib import Path

from legion.core._home import same_path
from legion.services.post._receipts import RECEIPT_SECONDS
from legion.services.post._topic_data import (
    CLOCK_SECONDS,
    Channel,
    Topic,
    TopicRef,
    orders_cutoff,
)


@dataclass(frozen=True)
class Addresses:
    guardians: dict[str, bool | None]
    repositories: frozenset[Path]
    revisions: frozenset[str]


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
    def resting(self) -> bool:
        return self.topic.id is not None and self.channel.mode == "simple"

    @property
    def letter_topic_name(self) -> str:
        if self.topic.id is None and self.channel.mode == "topics":
            return f"{self.channel.name}, outside topics"
        return self.topic.name

    @property
    def active(self) -> bool:
        return self.stopped_reason is None

    @property
    def stopped_reason(self) -> str | None:
        topic = self.topic
        if self.resting:
            return "This topic rests in simple mode"
        if topic.purpose is None:
            return "Nobody reads this topic"
        if not self.channel.supports(topic.purpose):
            return self._switch_on(topic.purpose)
        return f"This topic needs a {address}" if (address := topic.missing_address) else None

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
