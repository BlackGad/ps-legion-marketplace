import json
import stat
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from legion.core._atomic_write import atomic_write_bytes
from legion.core._guardian import Guardian
from legion.core._home import (
    check_guardian_id,
    guardian_profile,
    guardians_folder,
    is_reparse,
    owner_path_safe,
)
from legion.core._validate import Problem, finding

GUARDIAN_RECORD_FIX = "Restore a regular guardian.json with a name and one or more duties"
GUARDIAN_FOLDER_FIX = "Use a readable .legion/guardians folder without links"
_PROFILE_FIX = (
    "Use a readable Guardian folder with a lowercase ID and replace links with real copies. Move a directory at profile.md aside and create profile.md with the Guardian's instructions if missing"
)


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


def create_guardian(home: Path, guardian: Guardian, text: str) -> Path:
    profile = guardian_profile(home, guardian.id)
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
    atomic_write_bytes(record, _record_bytes(guardian))
