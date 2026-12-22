from collections.abc import Iterator
from pathlib import Path

from ps.di import DI

from legion.services.post._envelope import Envelope
from legion.services.post._error import PostError
from legion.services.post._letter import Letter
from legion.services.post._mail_store import MailStore
from legion.services.post._mailbox import Mailbox
from legion.services.post._manifest import Manifest
from legion.services.post._part import Part
from legion.services.post._part_stream import PartStream
from legion.services.post._post import Post


__all__ = ["Envelope", "Letter", "Mailbox", "MailStore", "Manifest", "Part", "PartStream", "Post", "PostError", "register_post"]


def register_post(container: DI, home: Path) -> None:
    def open_post() -> Iterator[Post]:
        with MailStore(home) as post:
            yield post

    container.register(Post).factory(open_post)
