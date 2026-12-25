from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from legion.core._settings_io import finished_letter_days
from legion.services.post._channel_mailbox import ChannelMailbox, LetterNotice
from legion.services.post._channels import Channels
from legion.services.post._delivery import Delivery
from legion.services.post._entries import Entries
from legion.services.post._error import storage_error
from legion.services.post._history import History
from legion.services.post._letters import Letters
from legion.services.post._mail_index import MailIndex
from legion.services.post._order_rights import OrderRights
from legion.services.post._owner_inbox import OwnerInbox
from legion.services.post._pack_files import PackFiles
from legion.services.post._program_keys import ProgramKeys
from legion.services.post._queue import Queue
from legion.services.post._reactions import Reactions
from legion.services.post._receipts import Receipts
from legion.services.post._topic_post import TopicPost
from legion.services.post._topics import Topics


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
    clock: Callable[[], float],
    guardian_exists: Callable[[str], bool],
    repository_root: Callable[[Path], Path],
    letter_notice: LetterNotice,
    entries_ready: Callable[[str], None],
    messages_per_minute: int,
    waiting_per_topic: int,
) -> Iterator[PostServices]:
    def finished_days() -> int | None:
        return finished_letter_days(home)

    def finished_cutoff() -> float:
        days = finished_days()
        return float("-inf") if days is None else clock() - days * 86400

    try:
        files = PackFiles(home)
        index = MailIndex(files.index(), Receipts(clock), session_exists, has_packs=PackFiles.has_packs(files.root))
        files.recover(index.letter_ids())
        entries = Entries(entries_ready)
        topics = Topics(index, clock, guardian_exists, repository_root, entries)
        queue = Queue(index, files, topics, clock, entries)
        history = History(index, topics, queue, clock, entries)

        def maintain() -> None:
            if index.available:
                files.retry_released(200)
                queue.maintain()
                for letter_id in index.clean(finished_cutoff, 200):
                    files.release(letter_id)

        services = PostServices(
            index=index,
            letters=Letters(index, files, Reactions(index, topics, clock, entries), clock, finished_cutoff),
            inbox=OwnerInbox(index, files, session_exists, clock, finished_days, finished_cutoff),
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
