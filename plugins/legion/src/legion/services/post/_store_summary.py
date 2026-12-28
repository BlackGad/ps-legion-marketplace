import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from legion.core._text import safe_text
from legion.services.post._error import PostError
from legion.services.post._mailbox import Mailbox
from legion.services.post._pack_files import POST_FOLDER, PackFiles
from legion.services.post._store_format import STORE_FORMAT

FORMAT_CHANGE = "This update stores letters in a new way."
# Keep these view names and columns readable by other versions, even when the tables change.
SUMMARY_SCHEMA = (
    """CREATE VIEW post_update_letters AS
       SELECT destination, taken_guardian FROM letters WHERE state IN ('new', 'taken')""",
    """CREATE VIEW post_update_outgoing AS
       SELECT id, created FROM entries WHERE settled IS NULL AND kind != 'command'""",
    """CREATE VIEW post_update_channels AS
       SELECT json_extract(data, '$.name') AS name, json_extract(data, '$.own_program') AS own_program
       FROM channels WHERE removed = 0""",
)


@dataclass(frozen=True)
class StoreSummary:
    letters: dict[str, int]
    outgoing: int
    channels: list[str]

    @property
    def has_pending(self) -> bool:
        return bool(self.letters or self.outgoing)

    @classmethod
    def read(cls, db: sqlite3.Connection, version: int, *, packs: set[str]) -> "StoreSummary | None":
        if not db.execute("SELECT 1 FROM sqlite_schema WHERE type = 'view' AND name IN ('post_update_letters', 'post_update_outgoing', 'post_update_channels')").fetchone():
            # Format 2 (Legion 0.54.0) has no update views, only the letters table, and calls a
            # finished letter 'handled'. A store that is not surely finished falls through and is kept.
            tables = [name for (name,) in db.execute("SELECT name FROM sqlite_schema WHERE type = 'table' AND name NOT GLOB 'sqlite_*'")]
            if version == 2 and tables:
                if tables == ["letters"]:
                    states = dict(db.execute("SELECT letter_id, state FROM letters"))
                    if set(states.values()) <= {"handled"} and packs <= states.keys():
                        return cls({}, 0, []) if states else None
            elif not packs:
                return None
        letters: dict[str, int] = {}
        for destination, holder, count in db.execute("SELECT destination, taken_guardian, count(*) FROM post_update_letters GROUP BY destination, taken_guardian"):
            mailbox = Mailbox.model_validate_json(destination)
            guardian = holder or mailbox.guardian
            name = f"Guardian {guardian}" if guardian else f"repository {mailbox.repository.name}" if mailbox.repository else "no Guardian or repository"
            letters[name] = letters.get(name, 0) + count
        return cls(
            letters,
            db.execute("SELECT count(*) FROM post_update_outgoing").fetchone()[0],
            sorted(f"{'own program' if own else 'channel'} {name}" for name, own in db.execute("SELECT name, own_program FROM post_update_channels")),
        )


def store_recovery(folder: Path, *, version: int | None = None) -> PostError:
    reason = "Legion could not read" if version is None else "This version of Legion cannot open"
    format_note = "." if version is None else f" (format {version})."
    return PostError(
        f"{reason} the letter store in {safe_text(str(folder))}{format_note} Install the Legion version that wrote it, or stop the service and move that folder away. "
        "Moving the folder gives up its letters.",
        code="unavailable",
    )


def check_store_format(home: Path, formats: set[int]) -> str | None:
    if not formats:
        return None
    folder = home / POST_FOLDER
    try:
        index = PackFiles.existing_index(home)
        if index is None:
            return None
        with closing(sqlite3.connect(f"{index.as_uri()}?mode=ro", uri=True)) as db:
            db.execute("BEGIN")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if formats == {version}:
                return None
            if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("Post index failed its check")
            summary = StoreSummary.read(db, version, packs=PackFiles.packs(index.parent))
            # These formats record a skill binding in channel data. The update view has only names and program flags.
            skill_channels = bool(
                summary
                and summary.channels
                and version in {15, 16, 17, 18}
                and db.execute("SELECT 1 FROM channels WHERE removed = 0 AND json_extract(data, '$.binding') IS NOT NULL LIMIT 1").fetchone()
            )
    except (OSError, ValueError, sqlite3.Error):
        raise store_recovery(folder) from None
    if summary is None:
        return None
    if summary.has_pending:
        count = sum(summary.letters.values())
        letters = f"{count} open {'letter' if count == 1 else 'letters'}"
        if count:
            names = ", ".join(f"{number} for {safe_text(name)}" for name, number in sorted(summary.letters.items()))
            letters += f" ({names})"
        outgoing = "1 message still waits" if summary.outgoing == 1 else f"{summary.outgoing} messages still wait"
        verb = "is" if count == 1 else "are"
        message = f"{FORMAT_CHANGE} There {verb} {letters}. {outgoing}. Finish or delete them in legion > Inbox > Show all letters, then run the update again."
        if version != STORE_FORMAT:
            message += f" If Inbox cannot open them, install the Legion version that wrote them, or stop the service and move {safe_text(str(folder))} away. Moving the folder gives up its letters."
        raise PostError(message, code="conflict")
    notice = f"{FORMAT_CHANGE} When Post starts, it will remove finished letters and receipts."
    if summary.channels:
        notice += f" Connect these again after updating ({safe_text(', '.join(summary.channels))})."
        if skill_channels:
            notice += " Stop their old keys at the provider."
    return notice
