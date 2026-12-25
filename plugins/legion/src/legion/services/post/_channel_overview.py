from typing import Literal

from pydantic import BaseModel, computed_field

from legion.services.post._topic_catalog import TopicStatus
from legion.services.post._topic_data import Channel, Entry


class ChannelOverview(BaseModel, frozen=True):
    channel: Channel
    detail: str = ""
    state: Literal["connected", "waiting", "expired", "off"]
    key_issued: float | None
    topics: list[TopicStatus]
    waiting: list[Entry]
    failed: list[Entry]
    unconfirmed: list[Entry]
    commands: list[Entry]

    @computed_field
    @property
    def id(self) -> str:
        return self.channel.id

    @computed_field
    @property
    def kind(self) -> str:
        return self.channel.binding.kind if self.channel.binding else "own-program"

    @property
    def provider(self) -> str:
        binding = self.channel.binding
        return f"{binding.title} · {binding.address}" if binding else "Own program"
