# A home as older releases left it. A later release adds what it leaves behind to this file.
import json
from pathlib import Path

from legion.core._home import settings_path
from test_post import add_format_two_letter, add_format_two_pack, make_format_two_index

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


def finished_old_letter_store(home: Path) -> None:
    # The store of Legion 0.54.0 with one letter that somebody received and finished.
    letter_id = "a" * 32
    add_format_two_letter(make_format_two_index(home), letter_id, "handled")
    add_format_two_pack(home, letter_id)
