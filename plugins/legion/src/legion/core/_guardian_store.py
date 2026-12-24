import json
import stat
from codecs import BOM_UTF8
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from legion.core._atomic_write import FileChangedError, atomic_write_bytes, retry_busy
from legion.core._guardian import Guardian
from legion.core._guardian_text import GuardianText, GuardianTextField
from legion.core._home import (
    check_guardian_id,
    guardian_profile,
    guardians_folder,
    is_reparse,
    owner_path_safe,
)
from legion.core._text import TextFormat, encode_text, text_tag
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


@dataclass(frozen=True)
class GuardianDetails:
    guardian: Guardian | None
    texts: dict[GuardianTextField, str]
    problem: Problem | None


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
        data = json.loads(retry_busy(lambda: path.read_text(encoding="utf-8-sig"), lambda error: error))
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
                if guardian_folder_empty(entry):
                    continue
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
            listing.problems[identifier] = _missing_record(identifier)
    return listing


def _missing_record(guardian: str) -> Problem:
    return finding(f"{guardian}/guardian.json is missing", f"Run legion --guardian {guardian} in a terminal to set its name and duty")


def read_guardian_details(home: Path, guardian: str) -> GuardianDetails:
    try:
        record = read_guardian(home, guardian)
    except (OSError, ValueError) as error:
        record = None
        problem = finding(str(error), GUARDIAN_RECORD_FIX)
    else:
        problem = _missing_record(guardian) if record is None else None

    texts: dict[GuardianTextField, str] = {}
    for field in ("profile.md", "notes.md"):
        try:
            texts[field] = read_guardian_text(home, guardian, field).text
        except (OSError, ValueError) as error:
            fix = _PROFILE_FIX if field == "profile.md" else "Use a regular notes.md file with UTF-8 text"
            text_problem = finding(" ".join(str(error).split()), fix)
            if field == "profile.md" or problem is None:
                problem = text_problem
    return GuardianDetails(record, texts, problem)


def _record_bytes(guardian: Guardian) -> bytes:
    data = {"name": guardian.name, "duties": guardian.duties}
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def guardian_folder_empty(folder: Path) -> bool:
    try:
        return next(folder.iterdir(), None) is None
    except OSError:
        return False


def create_guardian(home: Path, guardian: Guardian, text: str) -> Path:
    profile = guardian_profile(home, guardian.id)
    try:
        profile.parent.mkdir(parents=True)
    except FileExistsError:
        raise ValueError(f"{guardian.id} already exists; run legion again") from None
    _save_guardian_details(home, guardian)
    # The launcher's profile check sees the Guardian only after its details are ready.
    atomic_write_bytes(profile, text.encode("utf-8"), keep_mode=False)
    return profile


def save_guardian(home: Path, guardian: Guardian) -> None:
    if not guardian_profile(home, guardian.id).is_file():
        raise ValueError(f"Guardian {guardian.id} does not exist")
    _save_guardian_details(home, guardian)


def _save_guardian_details(home: Path, guardian: Guardian) -> None:
    record = _record(home, guardian.id)
    notes = guardian_notes(home, guardian.id)
    if not owner_path_safe(notes, home) or (notes.exists() and not notes.is_file()):
        raise ValueError(f"{guardian.id}/notes.md must be a regular file.")
    with suppress(FileExistsError):
        notes.touch(exist_ok=False)
    atomic_write_bytes(record, _record_bytes(guardian))


def edit_guardian(home: Path, guardian: str, edit: Callable[[Guardian], Guardian]) -> Guardian:
    while True:
        previous = read_guardian(home, guardian)
        if previous is None:
            raise ValueError(f"{guardian}/guardian.json is missing.")
        updated = edit(previous)
        if updated.id != guardian:
            raise ValueError("The Guardian ID cannot be changed.")
        if updated == previous:
            return updated
        try:
            _save_edit(
                _record(home, guardian),
                _record_bytes(updated),
                lambda previous=previous: read_guardian(home, guardian) == previous,
                "The Guardian name or duties changed meanwhile.",
            )
        except FileChangedError:
            continue
        return updated


def _read_text(home: Path, guardian: str, field: GuardianTextField) -> str | None:
    profile = guardian_profile(home, guardian)
    if not profile.is_file():
        problem = "is a directory" if profile.is_dir() else "is missing"
        raise ValueError(f"{guardian}/profile.md {problem}.")
    path = profile.with_name(field)
    if not owner_path_safe(path, home):
        raise ValueError(f"{guardian}/{field} must be free of links.")

    def read() -> str:
        if not stat.S_ISREG(path.stat().st_mode):
            raise ValueError(f"{guardian}/{field} must be a regular file.")
        return path.read_bytes().decode("utf-8")

    try:
        return retry_busy(read, lambda error: error)
    except FileNotFoundError:
        if field == "notes.md" and profile.is_file():
            return None
        raise ValueError(f"{guardian}/profile.md is missing.") from None
    except UnicodeError:
        raise ValueError(f"{guardian}/{field} must be UTF-8 text.") from None


def _editable_text(raw: str) -> str:
    return raw.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")


def read_guardian_text(home: Path, guardian: str, field: GuardianTextField) -> GuardianText:
    raw = _read_text(home, guardian, field)
    if raw is None:
        return GuardianText("", None)
    return GuardianText(_editable_text(raw), text_tag(raw))


def save_guardian_text(home: Path, guardian: str, field: GuardianTextField, text: str, *, tag: str | None) -> None:
    raw = _read_text(home, guardian, field)
    current_tag = text_tag(raw) if raw is not None else None
    changed = f"{guardian}/{field} changed meanwhile."
    if current_tag != tag:
        raise FileChangedError(changed)
    if _editable_text(raw or "") == text:
        return
    path = guardian_profile(home, guardian).with_name(field)
    original = raw or ""
    format = TextFormat("utf-8", BOM_UTF8 if original.startswith("\ufeff") else b"", "\r\n" if "\r\n" in original else "\n")
    _save_edit(path, encode_text(text, format, normalize_newlines=True), lambda: _read_text(home, guardian, field) == raw, changed)


def _save_edit(path: Path, data: bytes, current: Callable[[], bool], changed: str) -> None:
    try:
        retry_busy(lambda: atomic_write_bytes(path, data, verify=current), lambda error: error)
    except FileChangedError:
        raise FileChangedError(changed) from None
