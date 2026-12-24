from contextlib import AbstractContextManager
from typing import BinaryIO, Protocol

from legion.services.post._manifest import Manifest
from legion.services.post._topic_data import (
    Entry,
    OutsideMessage,
    OutsideReceipt,
    Result,
)
from legion.services.post._upload import Upload


class IncomingUpload(Protocol):
    @property
    def upload(self) -> Upload: ...

    @property
    def receipt(self) -> OutsideReceipt | None: ...


class ChannelOutbox(Protocol):
    def ready(self, channel: str) -> list[Entry]: ...

    def entry(self, channel: str, entry_id: str) -> Entry | None: ...

    def manifest(self, channel: str, entry_id: str) -> Manifest: ...

    def file(self, channel: str, entry_id: str, part_id: str) -> AbstractContextManager[BinaryIO]: ...

    def record(self, channel: str, entry_id: str, result: Result) -> None: ...


# The adapter identifies its channel before calling Post.
class ChannelPost(Protocol):
    @property
    def outgoing(self) -> ChannelOutbox: ...

    def bring(self, channel: str, message: OutsideMessage, manifest: Manifest) -> AbstractContextManager[IncomingUpload]: ...
