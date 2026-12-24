from contextlib import AbstractContextManager
from typing import Protocol

from legion.services.post._attachment import Attachment
from legion.services.post._envelope import Envelope, MailView
from legion.services.post._letter import Letter
from legion.services.post._mailbox import Mailbox
from legion.services.post._manifest import Manifest
from legion.services.post._reader import Reader
from legion.services.post._topic_post import TopicPost
from legion.services.post._upload import Upload


class Post(Protocol):
    @property
    def topics(self) -> TopicPost: ...

    def maintain(self) -> None: ...

    @property
    def available(self) -> bool: ...

    def upload(self, reader: Reader, destination: Mailbox, message_id: str, manifest: Manifest, *, reply_to: str | None = None) -> AbstractContextManager[Upload]: ...

    def waiting(self, reader: Reader, *, after: int = 0, limit: int = 100, view: MailView = "all") -> list[Envelope]: ...

    def fetch(self, reader: Reader, letter_id: str) -> Letter: ...

    def attachment(self, reader: Reader, letter_id: str, part_id: str) -> Attachment: ...

    def take(self, reader: Reader, letter_id: str) -> Letter: ...

    def put_back(self, reader: Reader, letter_id: str, taken_at: float) -> Envelope: ...

    def finish(self, reader: Reader, letter_id: str, note: str | None = None) -> Envelope: ...
