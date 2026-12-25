# The part supplied by an installed channel skill.

from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO, ClassVar, Protocol

from legion.services.post._manifest import BLOCK_BYTES, Manifest
from legion.services.post._topic_data import (
    Entry,
    OutsideMessage,
    OutsideReceipt,
    Result,
)


class KeyRefusedError(Exception):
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
    async def __call__(self, label: str, help_text: str, *, secret: bool = False) -> str: ...


@dataclass(frozen=True)
class Steps:
    ask: Ask
    show: Callable[[str], None]
    code: Callable[[str], str]
    wait: Callable[[str], None]


@dataclass(frozen=True)
class Incoming:
    message: OutsideMessage
    manifest: Manifest
    files: dict[str, Callable[[int], AsyncGenerator[bytes]]] = field(default_factory=dict, repr=False)


@dataclass(frozen=True)
class Delivery:
    block_bytes: ClassVar[int] = BLOCK_BYTES
    entry: Entry
    manifest: Manifest | None = None
    files: dict[str, BinaryIO] = field(default_factory=dict, repr=False)


class ChannelPart(Protocol):
    async def pair(self, steps: Steps) -> Identity: ...
    async def open(self, key: str, place: str, folder: Path) -> None: ...
    async def read(self) -> Incoming | None: ...
    async def acknowledge(self, message: OutsideMessage, receipt: OutsideReceipt) -> None: ...
    async def send(self, delivery: Delivery) -> Result: ...
    async def close(self) -> None: ...
