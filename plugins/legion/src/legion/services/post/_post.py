from collections.abc import Iterable
from typing import Protocol

from legion.services.post._envelope import Envelope
from legion.services.post._letter import Letter
from legion.services.post._mailbox import Mailbox
from legion.services.post._manifest import Manifest
from legion.services.post._part_stream import PartStream


class Post(Protocol):
    @property
    def available(self) -> bool: ...

    def send(self, source: Mailbox, destination: Mailbox, message_id: str, manifest: Manifest, streams: Iterable[PartStream], *, reply_to: str | None = None) -> str: ...

    def pending(self, mailbox: Mailbox, *, after: int = 0, limit: int = 100) -> list[Envelope]: ...

    def fetch(self, mailbox: Mailbox, letter_id: str) -> Letter: ...

    def confirm_delivery(self, mailbox: Mailbox, letter_id: str, session: str) -> Envelope: ...

    def confirm_handling(self, mailbox: Mailbox, letter_id: str, session: str) -> Envelope: ...
