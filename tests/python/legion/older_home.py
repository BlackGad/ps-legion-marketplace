# A home as older releases left it. A later release adds what it leaves behind to this file.
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from textwrap import dedent

from legion.core._home import settings_path

GUARDIAN = "keeper"


def make_older_home(home: Path) -> None:
    old_settings_with_a_channel_list(home)
    signed_in_account(home)
    guardian_with_a_profile_and_no_record(home)
    old_channels_folder(home)
    finished_old_letter_store(home)


def old_settings_with_a_channel_list(home: Path) -> None:
    settings = {
        "schemaVersion": 1,
        "agents": [{"id": "claude1", "tool": "claude", "configDir": str(home / ".legion/agents/claude1")}],
        "channels": [{"kind": "example", "chat": "old"}],
        "knowledgeEnabled": False,
    }
    path = settings_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(settings), encoding="utf-8")
    (path.parent / "notes.md").write_text("Speak plainly.\n", encoding="utf-8")


def signed_in_account(home: Path) -> None:
    folder = home / ".legion/agents/claude1"
    folder.mkdir(parents=True)
    (folder / ".credentials.json").write_text("{}", encoding="utf-8")


def guardian_with_a_profile_and_no_record(home: Path) -> None:
    folder = home / ".legion/guardians" / GUARDIAN
    folder.mkdir(parents=True)
    (folder / "profile.md").write_text("# Keeper\n", encoding="utf-8")
    (folder / "notes.md").write_text("", encoding="utf-8")


def old_channels_folder(home: Path) -> None:
    folder = home / ".legion/channels/example"
    folder.mkdir(parents=True)
    (folder / "token").write_text("not a real token\n", encoding="utf-8")


def old_letter_index(home: Path) -> Path:
    root = home / ".legion/service/post"
    root.mkdir(parents=True, mode=0o700)
    index = root / "index.sqlite3"
    # The complete index schema shipped in Legion 0.54.0.
    with closing(sqlite3.connect(index)) as db:
        db.executescript(
            dedent("""\
        CREATE TABLE letters (
            sequence INTEGER PRIMARY KEY AUTOINCREMENT,
            letter_id TEXT NOT NULL UNIQUE CHECK(length(letter_id) = 32 AND letter_id NOT GLOB '*[^0-9a-f]*'),
            source TEXT NOT NULL,
            destination TEXT NOT NULL,
            message_id TEXT NOT NULL,
            reply_to TEXT,
            state TEXT NOT NULL CHECK(state IN ('incoming', 'pending', 'delivered', 'handled')),
            saved_at REAL CHECK((state = 'incoming') = (saved_at IS NULL)),
            manifest_digest TEXT NOT NULL,
            size INTEGER NOT NULL CHECK(size >= 0),
            part_count INTEGER NOT NULL CHECK(part_count BETWEEN 0 AND 16),
            delivered_at REAL,
            delivered_by TEXT,
            handled_at REAL,
            handled_by TEXT
        );
        CREATE INDEX pending ON letters(destination, sequence) WHERE state IN ('pending', 'delivered');
        CREATE INDEX handled ON letters(handled_at) WHERE handled_at IS NOT NULL;
        CREATE UNIQUE INDEX repeats ON letters(source, message_id) WHERE state != 'incoming';
        PRAGMA user_version = 2;""")
        )
    return index


def finished_old_letter_store(home: Path) -> None:
    # Format 17 as far as a newer release reads it: the three update views over one finished letter and nothing waiting.
    root = home / ".legion/service/post"
    root.mkdir(parents=True, mode=0o700)
    with closing(sqlite3.connect(root / "index.sqlite3")) as db:
        db.executescript(
            dedent("""\
        CREATE TABLE letters (destination TEXT, taken_guardian TEXT, state TEXT);
        CREATE TABLE entries (id TEXT, created REAL, settled REAL, kind TEXT);
        CREATE TABLE channels (data TEXT, removed INTEGER);
        CREATE VIEW post_update_letters AS SELECT destination, taken_guardian FROM letters WHERE state IN ('new', 'taken');
        CREATE VIEW post_update_outgoing AS SELECT id, created FROM entries WHERE settled IS NULL AND kind != 'command';
        CREATE VIEW post_update_channels AS SELECT json_extract(data, '$.name') AS name, json_extract(data, '$.own_program') AS own_program FROM channels WHERE removed = 0;
        INSERT INTO letters VALUES ('{"guardian": "keeper"}', 'keeper', 'done');
        PRAGMA user_version = 17;""")
        )
