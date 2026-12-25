from typing import Literal

from pydantic import BaseModel, computed_field

from legion.services.post._topic_catalog import TopicStatus
from legion.services.post._topic_data import Channel, Entry


class ChannelOverview(BaseModel, frozen=True):
    # An own program channel as the owner sees it.

    channel: Channel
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
        return "own-program"
