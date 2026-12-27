from typing import Literal

from pydantic import BaseModel, computed_field

from legion.services.post._channel_errors import (
    CONNECTING,
    FAILED,
    INSTALLING,
    LOCKED,
    NO_SAFE,
    REFUSED,
    SKILL_MISSING,
    UNSUPPORTED_MODE,
)
from legion.services.post._topic_data import Channel, Entry, TopicStatus


CHANNEL_STATES = {"connected": "Connected", "waiting": "Waiting for the program", "expired": "Key expired", "off": "No key"}
_TRANSIENT = {CONNECTING, INSTALLING}
_SKILL_STATES = {*_TRANSIENT, LOCKED, NO_SAFE, REFUSED, SKILL_MISSING, UNSUPPORTED_MODE}


class ChannelHealth(BaseModel, frozen=True):
    id: str
    name: str
    kind: str
    state: str = "Unknown"

    @property
    def fault(self) -> bool:
        return self.state not in {*_TRANSIENT, CHANNEL_STATES["connected"], CHANNEL_STATES["waiting"], "Unknown"}


def channel_health(channel: Channel, key_state: str, detail: str) -> ChannelHealth:
    state = (detail if detail in _SKILL_STATES else FAILED) if detail else CHANNEL_STATES[key_state]
    return ChannelHealth(id=channel.id, name=channel.name, kind=channel.binding.kind if channel.binding else "own-program", state=state)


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
