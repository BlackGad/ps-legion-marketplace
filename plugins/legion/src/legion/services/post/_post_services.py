from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from pathlib import Path
from threading import Event

from legion.core._settings_io import finished_letter_days
from legion.services.post._channel_mailbox import ChannelMailbox, LetterNotice
from legion.services.post._channels import Channels
from legion.services.post._delivery import Delivery
from legion.services.post._entries import Entries
from legion.services.post._error import storage_error
from legion.services.post._history import History
from legion.services.post._letters import Letters
from legion.services.post._mail_index import MailIndex
from legion.services.post._mailbox import Mailbox
from legion.services.post._order_rights import OrderRights
from legion.services.post._owner_answers import OwnerAnswers
from legion.services.post._owner_inbox import OwnerInbox
from legion.services.post._pack_files import PackFiles
from legion.services.post._planned_letters import PlannedLetters
from legion.services.post._program_keys import ProgramKeys
from legion.services.post._queue import Queue
from legion.services.post._reactions import Reactions
from legion.services.post._reader import Reader
from legion.services.post._receipts import Receipts
from legion.services.post._topic_post import TopicPost
from legion.services.post._topics import Topics

# Limit each maintenance pass so it does not hold up mail.
CLEAN_BATCH = 200


@dataclass(frozen=True)
class PostServices:
    index: MailIndex
    letters: Letters
    planned: PlannedLetters
    inbox: OwnerInbox
    topics: Topics
    channels: Channels
    keys: ProgramKeys
    orders: OrderRights
    owner_answers: OwnerAnswers
    queue: Queue
    delivery: Delivery
    history: History
    topic_post: TopicPost
    channel: ChannelMailbox
    maintain: Callable[[], None]
    stop_maintenance: Callable[[], None]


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
    planned_notice: Callable[[Mailbox, Reader], bool],
    answer_notice: Callable[[Mailbox, str], bool],
    entries_ready: Callable[[str], None],
    messages_per_minute: int,
    waiting_per_topic: int,
) -> Iterator[PostServices]:
    try:
        files = PackFiles(home)
        index = MailIndex(files.index(), Receipts(clock), session_exists, partial(finished_letter_days, home), packs=PackFiles.packs(files.root), planned_ids=partial(PackFiles.planned_ids, home))
        files.recover(index.letter_ids())
        entries = Entries(entries_ready)
        topics = Topics(index, clock, guardian_exists, repository_root, entries)
        queue = Queue(index, files, topics, clock, entries)
        history = History(index, topics, queue, clock, entries, files)
        letters = Letters(index, files, Reactions(index, topics, clock, entries), clock)
        planned = PlannedLetters(home, index, letters, clock, planned_notice, known, repository_root)
        stopping = Event()

        def clean() -> None:
            if index.available:
                files.retry_released(CLEAN_BATCH)
                queue.maintain()
                files.release(index.clean(CLEAN_BATCH))

        def maintain() -> None:
            if index.available and not stopping.is_set():
                try:
                    planned.send_due(stopping.is_set, CLEAN_BATCH)
                finally:
                    if not stopping.is_set():
                        clean()

        services = PostServices(
            index=index,
            letters=letters,
            planned=planned,
            inbox=OwnerInbox(index, files, queue, known, activity, clock),
            topics=topics,
            channels=Channels(index, topics, clock, entries),
            keys=ProgramKeys(index, clock),
            orders=OrderRights(index, topics, clock),
            owner_answers=OwnerAnswers(index, files, clock, answer_notice),
            queue=queue,
            delivery=Delivery(index, files, topics, queue, clock, entries),
            history=history,
            topic_post=TopicPost(index, files, topics, clock, history, entries),
            channel=ChannelMailbox(index, files, topics, clock, letter_notice, messages_per_minute=messages_per_minute, waiting_per_topic=waiting_per_topic),
            maintain=maintain,
            stop_maintenance=stopping.set,
        )
        clean()
    except OSError as error:
        raise storage_error(error) from None
    try:
        yield services
    finally:
        index.available = False
