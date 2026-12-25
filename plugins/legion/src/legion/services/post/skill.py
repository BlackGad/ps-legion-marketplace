"""The API for a channel part supplied by an installed skill."""

from collections.abc import AsyncGenerator, Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO, ClassVar, Protocol

from legion.core._atomic_write import atomic_write_bytes
from legion.core._http import system_certificates, system_proxy
from legion.services.post._manifest import BLOCK_BYTES, Manifest
from legion.services.post._part import Part
from legion.services.post._topic_data import (
    Command,
    Entry,
    OutsideMessage,
    OutsideReceipt,
    Result,
)

__all__ = [
    "Ask",
    "atomic_write_bytes",
    "BLOCK_BYTES",
    "ChannelError",
    "ChannelPart",
    "Command",
    "Delivery",
    "Entry",
    "FileUnavailableError",
    "Identity",
    "Incoming",
    "IncomingFile",
    "KeyRefusedError",
    "Manifest",
    "OutsideMessage",
    "OutsideReceipt",
    "Part",
    "Refusal",
    "Result",
    "Steps",
    "system_certificates",
    "system_proxy",
]


class ChannelError(Exception):
    # A short explanation for the owner.
    pass


class FileUnavailableError(Exception):
    # The provider can no longer supply this file.
    pass


class KeyRefusedError(ChannelError):
    pass


@dataclass(frozen=True)
class Identity:
    account: str
    address: str
    writer: str
    person: str
    place: str
    code: str = field(repr=False)


class Ask(Protocol):
    async def __call__(self, label: str, help_text: str, *, secret_name: str | None = None) -> str: ...


@dataclass(frozen=True)
class Steps:
    ask: Ask
    show: Callable[[str], None]
    code: Callable[[str], str]
    wait: Callable[[str], None]


@dataclass(frozen=True)
class IncomingFile:
    file_id: str
    display_name: str
    download: Callable[[int], AsyncGenerator[bytes]] = field(repr=False)
    type: str = "application/octet-stream"
    voice: bool = False


@dataclass(frozen=True)
class Incoming:
    message: OutsideMessage
    text: str
    files: list[IncomingFile] = field(default_factory=list)


@dataclass(frozen=True)
class Refusal:
    id: str
    writer: str
    place: str
    reason: str


@dataclass(frozen=True)
class Delivery:
    block_bytes: ClassVar[int] = BLOCK_BYTES
    entry: Entry
    manifest: Manifest | None = None
    files: dict[str, BinaryIO] = field(default_factory=dict, repr=False)


class ChannelPart(Protocol):
    async def pair(self, steps: Steps) -> Identity: ...
    async def open(self, secrets: Mapping[str, str], place: str, folder: Path) -> None: ...
    async def read(self) -> Incoming | Refusal | None: ...
    async def acknowledge(self, message: OutsideMessage | Refusal, receipt: OutsideReceipt) -> None: ...
    async def send(self, delivery: Delivery) -> Result: ...
    async def close(self) -> None: ...
