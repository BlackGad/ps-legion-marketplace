import re
import sqlite3
from collections.abc import Callable
from uuid import uuid4

from legion.services.post._channel_change import ChannelChange
from legion.services.post._channel_save import ChannelSave
from legion.services.post._channel_setup import ChannelSetup
from legion.services.post._entries import Entries
from legion.services.post._error import PostError
from legion.services.post._mail_index import MailIndex, drop_orders, read_channel
from legion.services.post._topic_data import (
    CHANNEL_ID_LIMIT,
    Binding,
    Capabilities,
    Channel,
    ChannelEnds,
    Command,
)
from legion.services.post._topics import Topics


OTHER_ACCOUNT = "This belongs to another account. Connect a new channel for it."


def new_channel_id(db: sqlite3.Connection, name: str, kind: str) -> str:
    # The write transaction covers choosing the ID and saving it.
    base = re.sub(r"[^a-zA-Z0-9-]+", "-", name).lower().strip("-") or kind
    suffix = ""
    number = 1
    while True:
        candidate = base[: CHANNEL_ID_LIMIT - len(suffix)].rstrip("-") + suffix
        if not db.execute("SELECT 1 FROM channels WHERE id = ?", [candidate]).fetchone():
            return candidate
        number += 1
        suffix = f"-{number}"


class Channels:
    def __init__(self, index: MailIndex, topics: Topics, clock: Callable[[], float], entries: Entries) -> None:
        self.index = index
        self.topics = topics
        self.clock = clock
        self.entries = entries

    def channel_list(self) -> list[Channel]:
        with self.index.connection() as db:
            return [Channel.model_validate_json(row["data"]) for row in db.execute("SELECT data FROM channels WHERE removed = 0 ORDER BY id")]

    def configuration(self, channel: str) -> Channel:
        with self.index.connection() as db:
            config = read_channel(db, channel)
        if config is None:
            raise PostError("Choose a channel", code="missing")
        return config

    def change_options(self, channel: str, binding: Binding, options: dict[str, str], *, keep: Binding | None) -> ChannelSave:
        with self.index.transaction() as db:
            previous = read_channel(db, channel)
            if previous is None or previous.binding is None or previous.binding.kind != binding.kind:
                raise PostError("Choose a channel from a skill", code="missing")
            if previous.binding.account != binding.account:
                raise PostError(OTHER_ACCOUNT)
            if keep is not None and keep.reference == previous.binding.reference:
                discard = binding
                binding = binding.model_copy(update={"reference": keep.reference})
            else:
                discard = previous.binding
                if binding.reference != previous.binding.reference:
                    drop_orders(db, channel)
            updated = previous.model_copy(update={"binding": binding, "options": options})
            self._write_channel(db, previous, updated)
            return ChannelSave(channel, discard)

    def connect(self, setup: ChannelSetup, *, replace: str | None = None) -> ChannelSave:
        binding = setup.binding
        with self.index.transaction() as db:
            previous = read_channel(db, replace) if replace else None
            if replace:
                if previous is None or previous.binding is None or previous.binding.kind != binding.kind or previous.binding.account != binding.account:
                    raise PostError("Choose a key for the same account. Connect a new channel for another account.")
                channel = previous.model_copy(update={"binding": binding, "writer": setup.writer, "place": setup.place, "options": setup.options})
                drop_orders(db, channel.id)
            else:
                channel = setup.configuration(new_channel_id(db, setup.name, binding.kind))
            channel.validate_configuration(check_mode=replace is None)
            self._write_channel(db, previous, channel)
            if previous is None and len(channel.capabilities.modes) == 2:
                self.entries.queue_command(db, channel.id, Command(kind="mode_update", mode=channel.mode), self.clock())
            return ChannelSave(channel.id, previous.binding if previous else None)

    def update_capabilities(self, channel: str, capabilities: Capabilities) -> Channel:
        with self.index.transaction() as db:
            previous = read_channel(db, channel)
            if previous is None:
                raise PostError("Choose a channel", code="missing")
            if previous.capabilities == capabilities:
                return previous
            updated = previous.model_copy(update={"capabilities": capabilities})
            self._write_channel(db, previous, updated)
            return updated

    def change_channel(self, channel: str, change: ChannelChange) -> None:
        with self.index.transaction() as db:
            previous = read_channel(db, channel)
            if previous is None:
                raise PostError("This channel was deleted.", code="missing")
            updated = change.apply(previous, self.clock())
            updated.validate_configuration()
            ends = ChannelEnds.between(previous, updated, [item.topic for item in self.topics.saved(db, channel=channel)])
            self._agreed(ends.ids, change.ends)
            queued = self._write_channel(db, previous, updated)
        if queued:
            self.entries.signal(channel)

    @staticmethod
    def _agreed(ends: frozenset[str | None], agreed: frozenset[str | None]) -> None:
        if not ends <= agreed:
            raise PostError("Nothing changed. Another window added to what this ends.", code="conflict")

    def _write_channel(self, db: sqlite3.Connection, previous: Channel | None, channel: Channel) -> bool:
        # Return whether a command for the program now waits.
        db.execute(
            """INSERT INTO channels(id, data) VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET
               data = excluded.data""",
            [channel.id, channel.model_dump_json()],
        )
        if previous is None or previous == channel:
            return False
        if not channel.supports("talk"):
            db.execute("UPDATE topics SET orders_id = NULL WHERE channel = ?", [channel.id])
        caps = channel.capabilities
        queued = False
        at = self.clock()
        pairing_changed = previous.writer != channel.writer or previous.place != channel.place
        if pairing_changed or previous.capabilities != caps or previous.mode != channel.mode or previous.name != channel.name:
            db.execute("UPDATE topics SET revision = ? WHERE channel = ? AND removed = 0", [uuid4().hex, channel.id])
        if pairing_changed:
            db.execute(
                "UPDATE topics SET epoch = ?, changed_at = ?, last_session = NULL, orders_id = NULL WHERE channel = ? AND removed = 0",
                [uuid4().hex, at, channel.id],
            )
            db.execute(
                """UPDATE entries SET settled = COALESCE(settled, ?), outcome = CASE WHEN handed THEN 'unconfirmed' ELSE 'failed' END,
                       result_data = NULL, superseded = NULL, failure_code = 'pairing_changed'
                   WHERE channel = ? AND (settled IS NULL OR superseded = 'replaced') AND (kind != 'command' OR ?)""",
                [at, channel.id, previous.place != channel.place],
            )
        if previous.mode != channel.mode:
            # The part outside the topics is a different place in another mode.
            db.execute("UPDATE topics SET orders_id = NULL WHERE channel = ? AND id = ''", [channel.id])
        if previous.mode != channel.mode and channel.mode == "simple":
            db.execute(
                """UPDATE topics SET removed = 1, data = '', revision = '', epoch = '', changed_at = 0,
                       text_id = NULL, provider_id = NULL, established = 0, last_session = NULL, orders_id = NULL
                   WHERE channel = ? AND id != ''""",
                [channel.id],
            )
            db.execute(
                """UPDATE entries SET settled = ?, superseded = 'replaced', outcome = 'failed'
                   WHERE channel = ? AND settled IS NULL AND kind = 'command' AND json_extract(command, '$.kind') IN ('topic_add', 'topic_update')""",
                [at, channel.id],
            )
        if (previous.mode != channel.mode or previous.place != channel.place) and len(caps.modes) == 2:
            self.entries.queue_command(db, channel.id, Command(kind="mode_update", mode=channel.mode), at)
            queued = True
        if previous.place != channel.place:
            db.execute("UPDATE topics SET provider_id = NULL, established = 0 WHERE channel = ?", [channel.id])
            db.execute("DELETE FROM message_ids WHERE channel = ?", [channel.id])
            if channel.mode == "topics":
                for item in self.topics.saved(db, channel=channel.id):
                    if item.topic.id is not None:
                        self.entries.queue_command(db, channel.id, Command(kind="topic_add", topic=item.topic.id, name=item.topic.name), at)
                        queued = True
        # A new place knows no menu yet. A menu that comes back may find an old list there, also when it is empty now.
        shown = [] if previous.place != channel.place else previous.shown_menu
        if channel.has_menu and (not previous.has_menu or channel.shown_menu != shown):
            self.entries.queue_command(db, channel.id, Command(kind="menu_update", items=channel.shown_menu), at)
            queued = True
        return queued

    def remove_channel(self, channel: str, agreed: frozenset[str | None]) -> Binding | None:
        # `agreed` names the topics that the owner saw: nothing is removed when there are more now.
        with self.index.transaction() as db:
            used = frozenset(item.topic.id for item in self.topics.saved(db, channel=channel) if item.topic.purpose or item.topic.id is not None)
            self._agreed(used, agreed)
            config = read_channel(db, channel)
            db.execute("UPDATE channels SET removed = 1, data = '', dropped = 0, program_key_hash = NULL, key_issued = NULL, key_connected = 0 WHERE id = ?", [channel])
            db.execute("UPDATE topics SET removed = 1, data = '', text_id = NULL, provider_id = NULL, last_session = NULL, orders_id = NULL WHERE channel = ? AND removed = 0", [channel])
        return config.binding if config else None
