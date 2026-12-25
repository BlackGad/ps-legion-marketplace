# Letters, inboxes and the Post store.

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from pathlib import Path

from legion.core._settings_io import finished_letter_days
from legion.services.post._channel_mailbox import ChannelMailbox, LetterNotice
from legion.services.post._channels import Channels
from legion.services.post._clean_text import short_name
from legion.services.post._delivery import Delivery
from legion.services.post._entries import Entries
from legion.services.post._envelope import (
    LETTER_ID,
    Envelope,
    Letter,
    LetterId,
    MailView,
)
from legion.services.post._error import PostCode, PostError, storage_error
from legion.services.post._history import History
from legion.services.post._inbox_models import (
    REVISION_PATTERN,
    ExpiringLetters,
    InboxAttention,
    InboxChanged,
    InboxLetter,
    InboxListing,
    InboxReason,
    InboxRequest,
    InboxRow,
    InboxSelection,
)
from legion.services.post._letters import Letters
from legion.services.post._mail_index import MailIndex
from legion.services.post._mailbox import GuardianName, Mailbox
from legion.services.post._manifest import BLOCK_BYTES, METADATA_LIMIT, Manifest
from legion.services.post._order_rights import OrderRights
from legion.services.post._owner_inbox import OwnerInbox, finished_matches
from legion.services.post._pack_files import POST_FOLDER, PackFiles
from legion.services.post._part import PART_ID, Attachment, Part
from legion.services.post._program_keys import ProgramKeys
from legion.services.post._queue import Queue
from legion.services.post._reactions import Reactions
from legion.services.post._reader import Reader
from legion.services.post._receipts import Receipts
from legion.services.post._store_format import (
    FORMAT_FILE,
    STORE_FORMAT,
    parse_format,
    read_plugin_format,
)
from legion.services.post._store_summary import check_store_format, store_recovery
from legion.services.post._submission import Submission, Work
from legion.services.post._topic_data import PostData
from legion.services.post._topic_post import TopicPost
from legion.services.post._topics import Topics
from legion.services.post._upload import Upload

__all__ = [
    "LETTER_ID",
    "PART_ID",
    "GuardianName",
    "LetterId",
    "InboxAttention",
    "InboxReason",
    "Letters",
    "OwnerInbox",
    "PostServices",
    "open_post",
    "Attachment",
    "BLOCK_BYTES",
    "check_store_format",
    "Envelope",
    "ExpiringLetters",
    "finished_matches",
    "FORMAT_FILE",
    "InboxChanged",
    "InboxLetter",
    "InboxListing",
    "InboxRequest",
    "InboxRow",
    "InboxSelection",
    "Letter",
    "Mailbox",
    "MailView",
    "Manifest",
    "METADATA_LIMIT",
    "parse_format",
    "Part",
    "POST_FOLDER",
    "PostCode",
    "PostData",
    "PostError",
    "read_plugin_format",
    "Reader",
    "REVISION_PATTERN",
    "short_name",
    "STORE_FORMAT",
    "store_recovery",
    "Submission",
    "Upload",
    "Work",
]


@dataclass(frozen=True)
class PostServices:
    index: MailIndex
    letters: Letters
    inbox: OwnerInbox
    topics: Topics
    channels: Channels
    keys: ProgramKeys
    orders: OrderRights
    queue: Queue
    delivery: Delivery
    history: History
    topic_post: TopicPost
    channel: ChannelMailbox
    maintain: Callable[[], None]


@contextmanager
def open_post(
    home: Path,
    *,
    session_exists: Callable[[str], bool],
    known: Callable[[Mailbox], bool],
    activity: Callable[[str], datetime | None],
    clock: Callable[[], float],
    guardian_exists: Callable[[str], bool],
    repository_root: Callable[[Path], Path],
    letter_notice: LetterNotice,
    entries_ready: Callable[[str], None],
    messages_per_minute: int,
    waiting_per_topic: int,
) -> Iterator[PostServices]:
    try:
        files = PackFiles(home)
        index = MailIndex(files.index(), Receipts(clock), session_exists, partial(finished_letter_days, home), has_packs=PackFiles.has_packs(files.root))
        files.recover(index.letter_ids())
        entries = Entries(entries_ready)
        topics = Topics(index, clock, guardian_exists, repository_root, entries)
        queue = Queue(index, files, topics, clock, entries)
        history = History(index, topics, queue, clock, entries)

        def maintain() -> None:
            if index.available:
                files.retry_released(200)
                queue.maintain()
                files.release(index.clean(200))

        services = PostServices(
            index=index,
            letters=Letters(index, files, Reactions(index, topics, clock, entries), clock),
            inbox=OwnerInbox(index, files, queue, known, activity, session_exists, clock),
            topics=topics,
            channels=Channels(index, topics, clock, entries),
            keys=ProgramKeys(index, clock),
            orders=OrderRights(index, topics, clock),
            queue=queue,
            delivery=Delivery(index, files, topics, queue, clock, entries),
            history=history,
            topic_post=TopicPost(index, files, topics, clock, history, entries),
            channel=ChannelMailbox(index, files, topics, clock, letter_notice, messages_per_minute=messages_per_minute, waiting_per_topic=waiting_per_topic),
            maintain=maintain,
        )
        maintain()
    except OSError as error:
        raise storage_error(error) from None
    try:
        yield services
    finally:
        index.available = False
