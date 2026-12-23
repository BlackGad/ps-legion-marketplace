import json
import os
import re
import stat
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from filelock import FileLock

from legion.core._atomic_write import FileChangedError, atomic_write_bytes, retry_busy
from legion.core._guardian import Guardian
from legion.core._guardian_text import GuardianText, GuardianTextField
from legion.core._home import (
    check_guardian_id,
    guardian_profile,
    guardians_folder,
    guardians_lock,
    is_reparse,
    owner_path_safe,
)
from legion.core._text import text_tag
from legion.core._validate import Problem, finding

GUARDIAN_RECORD_FIX = "Restore a regular guardian.json with a name and one or more duties"
GUARDIAN_FOLDER_FIX = "Use a readable .legion/guardians folder without links"
_PROFILE_FIX = (
    "Use a readable Guardian folder with a lowercase ID and replace links with real copies. Move a directory at profile.md aside and create profile.md with the Guardian's instructions if missing"
)
_DELETED = ".deleted-"


@dataclass
class GuardianListing:
    guardians: dict[str, Guardian | None]
    problems: dict[str, Problem]


def guardian_notes(home: Path, guardian: str) -> Path:
    check_guardian_id(guardian)
    return guardians_folder(home) / guardian / "notes.md"


def _record(home: Path, guardian: str) -> Path:
    path = guardian_notes(home, guardian).with_name("guardian.json")
    if not owner_path_safe(path, home):
        raise ValueError(f"{guardian}/guardian.json is linked")
    return path


def read_guardian(home: Path, guardian: str) -> Guardian | None:
    path = _record(home, guardian)
    try:
        if not stat.S_ISREG(path.stat().st_mode):
            raise ValueError("Use a regular file.")
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict) or data.keys() != {"name", "duties"}:
            raise ValueError("Expected name and duties.")
        name, duties = data["name"], data["duties"]
        if not isinstance(name, str) or not isinstance(duties, list) or not all(isinstance(duty, str) for duty in duties):
            raise ValueError("Use text for the name and a list of text duties.")
        return Guardian(guardian, name, duties)
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError):
        raise ValueError(f"{guardian}/guardian.json is unreadable") from None
    except ValueError as error:
        raise ValueError(f"{guardian}/guardian.json is invalid. {error}") from None


def list_guardians(home: Path) -> GuardianListing:
    listing = GuardianListing({}, {})
    try:
        entries = sorted(guardians_folder(home).iterdir())
    except FileNotFoundError:
        return listing
    for entry in entries:
        identifier = entry.name
        if identifier.startswith(_DELETED):
            continue
        try:
            if not is_reparse(entry) and not entry.is_dir():
                continue
            profile = guardian_profile(home, identifier)
            if not profile.is_file():
                problem = "is a directory" if profile.is_dir() else "is missing"
                raise ValueError(f"{identifier}/profile.md {problem}")
        except (OSError, ValueError) as error:
            listing.problems[identifier] = finding(" ".join(str(error).split()), _PROFILE_FIX)
            continue
        listing.guardians[identifier] = None
        try:
            guardian = read_guardian(home, identifier)
        except ValueError as error:
            listing.problems[identifier] = finding(str(error), GUARDIAN_RECORD_FIX)
            continue
        listing.guardians[identifier] = guardian
        if guardian is None:
            listing.problems[identifier] = finding(f"{identifier}/guardian.json is missing", f"Run legion --guardian {identifier} in a terminal to set its name and duty")
    return listing


def _record_bytes(guardian: Guardian) -> bytes:
    data = {"name": guardian.name, "duties": guardian.duties}
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def guardian_id_taken(home: Path, guardian: str) -> bool:
    check_guardian_id(guardian)
    root = guardians_folder(home)
    return os.path.lexists(root / guardian) or os.path.lexists(root / (_DELETED + guardian))


def create_guardian(home: Path, guardian: Guardian, text: str) -> Path:
    profile = guardian_profile(home, guardian.id)
    if guardian_id_taken(home, guardian.id):
        raise ValueError(f"{guardian.id} already exists")
    try:
        profile.parent.mkdir(parents=True)
    except FileExistsError:
        raise ValueError(f"{guardian.id} already exists") from None
    profile.write_text(text, encoding="utf-8", newline="\n")
    save_guardian(home, guardian)
    return profile


def save_guardian(home: Path, guardian: Guardian) -> None:
    if not guardian_profile(home, guardian.id).is_file():
        raise ValueError(f"Guardian {guardian.id} does not exist")
    record = _record(home, guardian.id)
    notes = guardian_notes(home, guardian.id)
    if not owner_path_safe(notes, home) or (notes.exists() and not notes.is_file()):
        raise ValueError(f"{guardian.id}/notes.md must be a regular file.")
    with suppress(FileExistsError):
        notes.touch(exist_ok=False)
    atomic_write_bytes(record, _record_bytes(guardian), create_parent=False)


def change_guardian(home: Path, previous: Guardian, *, name: str | None = None, duties: list[str] | None = None) -> Guardian:
    guardian = previous.id
    updated = Guardian(
        guardian,
        previous.name if name is None else name,
        previous.duties if duties is None else [re.sub(r"\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]", " ", duty) for duty in duties],
    )

    def current() -> bool:
        return guardian_profile(home, guardian).is_file() and read_guardian(home, guardian) == previous

    if not current():
        raise FileChangedError("The Guardian name or duties changed meanwhile.")
    if updated != previous:
        _save_edit(_record(home, guardian), _record_bytes(updated), current, "The Guardian name or duties changed meanwhile.")
    return updated


def read_guardian_text(home: Path, guardian: str, field: GuardianTextField) -> GuardianText:
    profile = guardian_profile(home, guardian)
    if not profile.is_file():
        raise ValueError(f"Guardian {guardian} does not exist")
    if field == "profile.md":
        path = profile
    elif field == "notes.md":
        path = guardian_notes(home, guardian)
    else:
        raise ValueError("Choose the Guardian's profile.md or notes.md.")
    if not owner_path_safe(path, home):
        raise ValueError(f"{guardian}/{field} must be free of links.")

    def read() -> str:
        if not stat.S_ISREG(path.stat().st_mode):
            raise ValueError(f"{guardian}/{field} must be a regular file.")
        return path.read_bytes().decode("utf-8")

    try:
        raw = retry_busy(read, lambda error: error)
    except FileNotFoundError:
        if field == "notes.md" and profile.is_file():
            return GuardianText("", None)
        raise ValueError(f"Guardian {guardian} does not exist") from None
    except UnicodeError:
        raise ValueError(f"{guardian}/{field} must be UTF-8 text.") from None
    return GuardianText(raw.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n"), text_tag(raw))


def save_guardian_text(home: Path, guardian: str, field: GuardianTextField, text: str, *, tag: str | None) -> None:
    current = read_guardian_text(home, guardian, field)
    changed = f"{guardian}/{field} changed meanwhile."
    if current.tag != tag:
        raise FileChangedError(changed)
    if current.text == text:
        return
    path = guardian_profile(home, guardian).with_name(field)
    _save_edit(path, text.encode("utf-8"), lambda: read_guardian_text(home, guardian, field).tag == tag, changed)


def _save_edit(path: Path, data: bytes, current: Callable[[], bool], changed: str) -> None:
    try:
        retry_busy(lambda: atomic_write_bytes(path, data, verify=current, create_parent=False), lambda error: error)
    except FileChangedError:
        raise FileChangedError(changed) from None


def retire_guardian(home: Path, guardian: str) -> Path | None:
    check_guardian_id(guardian)
    root = guardians_folder(home)
    source, retired = root / guardian, root / (_DELETED + guardian)
    with FileLock(guardians_lock(home)):
        for path in (source, retired):
            if not owner_path_safe(path, home) or (path.exists() and not path.is_dir()):
                raise ValueError(f"Guardian {guardian} needs a regular folder without links.")
        if retired.exists():
            if source.exists():
                raise ValueError(f"Guardian {guardian} is already reserved for deletion.")
            return retired
        try:
            return source.rename(retired)
        except FileNotFoundError:
            return None
