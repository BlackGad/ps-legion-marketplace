from collections.abc import Callable, Iterator
from pathlib import Path

from ps.di import DI

from legion.services.post._envelope import Envelope
from legion.services.post._error import PostError
from legion.services.post._letter import Letter
from legion.services.post._mail_store import MailStore
from legion.services.post._mailbox import Mailbox
from legion.services.post._manifest import Manifest
from legion.services.post._part import Part
from legion.services.post._post import MailView, Post
from legion.services.post._reader import Reader
from legion.services.post._upload import Upload


__all__ = ["Envelope", "Letter", "Mailbox", "MailView", "MailStore", "Manifest", "Part", "Post", "PostError", "Reader", "Upload", "register_post"]


def register_post(container: DI, home: Path, session_exists: Callable[[str], bool]) -> None:
    def open_post() -> Iterator[Post]:
        with MailStore(home, session_exists=session_exists) as post:
            yield post

    container.register(Post).factory(open_post)
