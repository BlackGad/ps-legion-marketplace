import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, computed_field

from legion.services.post._channel_errors import FAILED, LOCKED, NO_SAFE, REFUSED
from legion.services.post._error import PostError
from legion.services.post._pack_files import PackFiles
from legion.services.post._topic_data import Channel, Entry, TopicStatus


CHANNEL_STATES = {"connected": "Connected", "waiting": "Waiting for the program", "expired": "Key expired", "off": "No key"}
_TRANSIENT = {"Connecting", "Installing packages…"}
_SKILL_STATES = {*_TRANSIENT, LOCKED, NO_SAFE, REFUSED, "Install the channel skill", "Choose a supported mode"}


class ChannelHealth(BaseModel, frozen=True):
    id: str
    name: str
    kind: str
    state: str = "Unknown"

    @property
    def fault(self) -> bool:
        return self.state not in {*_TRANSIENT, CHANNEL_STATES["connected"], CHANNEL_STATES["waiting"], "Unknown"}


def offline_channels(home: Path) -> list[ChannelHealth]:
    try:
        index = PackFiles.existing_index(home)
        if index is not None:
            with closing(sqlite3.connect(f"{index.as_uri()}?mode=ro", uri=True, timeout=0.2)) as db:
                rows = db.execute("SELECT id, json_extract(data, '$.name'), json_extract(data, '$.binding.kind') FROM channels WHERE removed = 0 ORDER BY id")
                return [ChannelHealth(id=id, name=name, kind=kind or "own-program") for id, name, kind in rows]
    except (OSError, ValueError, sqlite3.Error, PostError):
        pass  # The service or Post already has its own issue.
    return []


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
