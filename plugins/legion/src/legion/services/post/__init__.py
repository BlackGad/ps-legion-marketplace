from collections.abc import Callable, Iterator
from pathlib import Path

from ps.di import DI

from legion.core._home import resolve_directory
from legion.services.post._channel_change import CapabilitySwitch, ChannelChange, switched
from legion.services.post._channel_mailbox import LetterNotice
from legion.services.post._channel_overview import ChannelOverview
from legion.services.post._channel_post import ChannelOutbox, ChannelPost
from legion.services.post._envelope import Envelope, MailView
from legion.services.post._error import PostError
from legion.services.post._letter import Letter
from legion.services.post._mail_store import MailStore
from legion.services.post._mailbox import Mailbox
from legion.services.post._menu_change import MenuChange
from legion.services.post._manifest import Manifest
from legion.services.post._part import Part
from legion.services.post._post import Post
from legion.services.post._program_keys import IssuedKey
from legion.services.post._reader import Reader
from legion.services.post._submission import Submission
from legion.services.post._topic_catalog import TopicCatalog, TopicStatus
from legion.services.post._topic_change import Pick, TopicChange
from legion.services.post._topic_data import (
    COMMAND_PATTERN,
    Capabilities,
    Channel,
    ChannelEnds,
    Command,
    Ends,
    Entry,
    Filters,
    MenuAction,
    MenuItem,
    Message,
    Mode,
    OrderAnswer,
    OrderConsent,
    OutsideMessage,
    OutsideReceipt,
    PostData,
    REPORT_ACTIONS,
    ReceiptFields,
    ReportAction,
    Result,
    SendReceipt,
    Topic,
    orders_count_note,
)
from legion.services.post._upload import Upload

__all__ = [
    "COMMAND_PATTERN",
    "Capabilities",
    "CapabilitySwitch",
    "Channel",
    "ChannelChange",
    "ChannelEnds",
    "ChannelOutbox",
    "ChannelOverview",
    "ChannelPost",
    "Command",
    "Ends",
    "Entry",
    "Envelope",
    "Filters",
    "IssuedKey",
    "Letter",
    "MailStore",
    "MailView",
    "Mailbox",
    "Manifest",
    "MenuAction",
    "MenuChange",
    "MenuItem",
    "Message",
    "Mode",
    "OrderAnswer",
    "OrderConsent",
    "OutsideMessage",
    "OutsideReceipt",
    "Part",
    "Pick",
    "Post",
    "PostData",
    "PostError",
    "REPORT_ACTIONS",
    "Reader",
    "ReceiptFields",
    "ReportAction",
    "Result",
    "SendReceipt",
    "Submission",
    "Topic",
    "TopicCatalog",
    "TopicChange",
    "TopicStatus",
    "Upload",
    "orders_count_note",
    "register_post",
    "switched",
]


def register_post(
    container: DI,
    home: Path,
    session_exists: Callable[[str], bool],
    *,
    guardian_exists: Callable[[str], bool] = lambda _: True,
    repository_root: Callable[[Path], Path] = resolve_directory,
    letter_notice: LetterNotice = lambda *_: None,
    entries_ready: Callable[[str], None] = lambda _: None,
) -> None:
    def open_post() -> Iterator[Post]:
        with MailStore(home, session_exists=session_exists, guardian_exists=guardian_exists, repository_root=repository_root, letter_notice=letter_notice, entries_ready=entries_ready) as post:
            yield post

    container.register(Post).factory(open_post)
