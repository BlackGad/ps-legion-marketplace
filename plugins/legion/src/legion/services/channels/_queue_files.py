import logging
import os
import time
from collections.abc import Callable, Iterator
from contextlib import suppress
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Literal

from filelock import FileLock
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
)

from legion.core._atomic_write import atomic_write_bytes


class ChannelFile(BaseModel):
    kind: Literal["voice", "audio", "photo", "video", "document"]
    path: str | None = None
    name: str | None = None
    size: int | None = None
    skipped: str | None = None


class ChannelMessage(BaseModel):
    model_config = ConfigDict(strict=True, serialize_by_alias=True, validate_by_name=True)
    id: str
    sender: str = Field(validation_alias="from", serialization_alias="from")
    text: str
    at: str
    reply_to: str | None
    files: list[ChannelFile]


@dataclass(frozen=True)
class QueuedMessages:
    messages: list[ChannelMessage]
    more: bool = False


_MESSAGE_DATA = TypeAdapter(dict[str, object])


def _message_files(folder: Path) -> Iterator[Path]:
    return (item for item in folder.glob("*.json") if not item.name.startswith("."))


def folder_has_pending(folder: Path) -> bool:
    return any(item.is_file() for item in _message_files(folder / "new"))


def _message_lock(folder: Path) -> FileLock:
    return FileLock(folder / ".messages.lock", timeout=2)


def store(folder: Path, name: str, data: bytes) -> bool:
    new = folder / "new"
    new.mkdir(parents=True, exist_ok=True)
    done = folder / "done"
    with _message_lock(folder):
        if (new / name).exists() or (done / name).exists():
            return False
        done.mkdir(exist_ok=True)
        atomic_write_bytes(new / name, data, keep_mode=False)
    return True


def read_messages(
    folder: Path,
    max_tokens: int | None,
    *,
    warn: Callable[[str], None] = logging.warning,
) -> QueuedMessages:
    if not folder.is_dir():
        return QueuedMessages([])
    tokens = 20_000 if max_tokens is None else max_tokens
    budget = 2 * max(1_000, tokens) if tokens else 0
    size = 0
    messages: list[ChannelMessage] = []
    with _message_lock(folder):
        done = folder / "done"
        done.mkdir(exist_ok=True)
        now = time.time()
        cutoff = now - timedelta(days=7).total_seconds()
        with suppress(OSError):
            for item in _message_files(done):
                with suppress(OSError):
                    if item.is_file() and item.stat().st_mtime < cutoff:
                        for file in (folder / "files").glob(f"{item.stem}-*"):
                            file.unlink()
                        item.unlink()
        for item in sorted(_message_files(folder / "new")):
            try:
                if not item.is_file():
                    continue
                data = _MESSAGE_DATA.validate_json(item.read_bytes())
                data.setdefault("id", item.stem)
                message = ChannelMessage.model_validate(data)
            except ValueError:
                with suppress(OSError):
                    item.rename(item.with_name(f".invalid-{item.name}"))
                warn(f"skipped unreadable message file {item.name}")
                continue
            except OSError:
                warn(f"skipped unreadable message file {item.name}")
                continue
            cost = len(message.model_dump_json(by_alias=True)) + bool(messages) if budget else 0
            if messages and size + cost > budget:
                return QueuedMessages(messages, more=True)
            try:
                os.utime(item, (now, now))
                item.rename(done / item.name)
            except OSError:
                warn(f"could not move message file {item.name}")
                continue
            messages.append(message)
            size += cost
    return QueuedMessages(messages)
