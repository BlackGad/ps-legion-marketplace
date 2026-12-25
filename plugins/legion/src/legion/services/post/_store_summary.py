import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path

from legion.services.post._error import PostError
from legion.services.post._mailbox import Mailbox
from legion.services.post._pack_files import PackFiles

# Keep these view names and columns readable by other versions, even when the tables change.
SUMMARY_SCHEMA = (
    """CREATE VIEW post_update_letters AS
       SELECT destination, taken_guardian FROM letters WHERE state IN ('new', 'taken')""",
    """CREATE VIEW post_update_outgoing AS
       SELECT id FROM entries WHERE settled IS NULL""",
    """CREATE VIEW post_update_channels AS
       SELECT json_extract(data, '$.name') AS name, json_extract(data, '$.own_program') AS own_program
       FROM channels WHERE removed = 0""",
)


@dataclass(frozen=True)
class StoreSummary:
    letters: dict[str, int] = field(default_factory=dict)
    outgoing: int = 0
    channels: list[str] = field(default_factory=list)

    @property
    def has_pending(self) -> bool:
        return bool(self.letters or self.outgoing)

    @classmethod
    def read(cls, db: sqlite3.Connection) -> "StoreSummary":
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


def read_store_summary(home: Path, formats: set[int]) -> StoreSummary | None:
    index = PackFiles.existing_index(home)
    if index is None:
        return None
    with closing(sqlite3.connect(f"{index.as_uri()}?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if formats == {version}:
            return None
        if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise PostError("Post index is damaged", code="unavailable")
        return StoreSummary.read(db)
