import json
import os
import re
import stat
from codecs import BOM_UTF8
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from legion.core import _settings_io
from legion.core._atomic_write import FileChangedError, atomic_write_bytes, retry_busy
from legion.core._clear_folder import FolderEntryBusyError, clear_folder
from legion.core._home import (
    check_guardian_id,
    is_reparse,
    owner_path_safe,
)
from legion.core._text import TextFormat, encode_text, text_tag
from legion.core._validate import Problem, finding, problem_line
from legion.services.guardians._guardian import Guardian
from legion.services.guardians._guardian_choice import GuardianChoice
from legion.services.guardians._guardian_text import GuardianText, GuardianTextField
from legion.services.guardians._overseer_error import OverseerError
from legion.services.sessions._session_store import SessionStore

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


@dataclass(frozen=True)
class GuardianFiles:
    folder: Path
    profile: Path
    notes: Path
    record: Path


def _missing_record(guardian: str) -> Problem:
    return finding(f"{guardian}/guardian.json is missing", f"Run legion --guardian {guardian} in a terminal to set its name and duty")


def _record_bytes(guardian: Guardian) -> bytes:
    data = {"name": guardian.name, "duties": guardian.duties}
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def guardian_folder_empty(folder: Path) -> bool:
    try:
        return next(folder.iterdir(), None) is None
    except OSError:
        return False


def _editable_text(raw: str) -> str:
    return raw.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")


def _save_edit(path: Path, data: bytes, current: Callable[[], bool], changed: str) -> None:
    try:
        retry_busy(lambda: atomic_write_bytes(path, data, verify=current))
    except FileChangedError:
        raise FileChangedError(changed) from None


class GuardianStore:
    def __init__(self, home: Path) -> None:
        self.home = home

    def files(self, guardian: str, *, check_folder: bool = False) -> GuardianFiles:
        # Keep the lexical paths for context diagnostics on missing or linked files.
        check_guardian_id(guardian)
        root = self.guardians_folder() if check_folder else self._root
        folder = root / guardian
        return GuardianFiles(folder, folder / "profile.md", folder / "notes.md", folder / "guardian.json")

    def guardian_notes(self, guardian: str) -> Path:
        return self.files(guardian, check_folder=True).notes

    def _record(self, guardian: str) -> Path:
        path = self.files(guardian, check_folder=True).record
        if not owner_path_safe(path, self.home):
            raise ValueError(f"{guardian}/guardian.json is linked")
        return path

    def read_guardian(self, guardian: str) -> Guardian | None:
        path = self._record(guardian)
        try:
            if not stat.S_ISREG(path.stat().st_mode):
                raise ValueError("Use a regular file.")
            data = json.loads(retry_busy(lambda: path.read_text(encoding="utf-8-sig")))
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

    def list_guardians(self) -> GuardianListing:
        listing = GuardianListing({}, {})
        try:
            entries = sorted(self.guardians_folder().iterdir())
        except FileNotFoundError:
            return listing
        for entry in entries:
            identifier = entry.name
            try:
                if not is_reparse(entry) and not entry.is_dir():
                    continue
                profile = self.guardian_profile(identifier)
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
                guardian = self.read_guardian(identifier)
            except ValueError as error:
                listing.problems[identifier] = finding(str(error), GUARDIAN_RECORD_FIX)
                continue
            listing.guardians[identifier] = guardian
            if guardian is None:
                listing.problems[identifier] = _missing_record(identifier)
        return listing

    def read_guardian_details(self, guardian: str) -> GuardianDetails:
        try:
            record = self.read_guardian(guardian)
        except (OSError, ValueError) as error:
            record = None
            problem = finding(str(error), GUARDIAN_RECORD_FIX)
        else:
            problem = _missing_record(guardian) if record is None else None

        texts: dict[GuardianTextField, str] = {}
        for field in ("profile.md", "notes.md"):
            try:
                texts[field] = self.read_guardian_text(guardian, field).text
            except (OSError, ValueError) as error:
                fix = _PROFILE_FIX if field == "profile.md" else "Use a regular notes.md file with UTF-8 text"
                text_problem = finding(" ".join(str(error).split()), fix)
                if field == "profile.md" or problem is None:
                    problem = text_problem
        return GuardianDetails(record, texts, problem)

    def create_guardian(self, guardian: Guardian, text: str) -> Path:
        profile = self.guardian_profile(guardian.id)
        try:
            profile.parent.mkdir(parents=True)
        except FileExistsError:
            raise ValueError(f"{guardian.id} already exists; run legion again") from None
        self._save_guardian_details(guardian)
        # The launcher's profile check sees the Guardian only after its details are ready.
        atomic_write_bytes(profile, text.encode("utf-8"), keep_mode=False)
        return profile

    def save_guardian(self, guardian: Guardian) -> None:
        if not self.guardian_profile(guardian.id).is_file():
            raise ValueError(f"Guardian {guardian.id} does not exist")
        self._save_guardian_details(guardian)

    def _save_guardian_details(self, guardian: Guardian) -> None:
        record = self._record(guardian.id)
        notes = self.guardian_notes(guardian.id)
        if not owner_path_safe(notes, self.home) or (notes.exists() and not notes.is_file()):
            raise ValueError(f"{guardian.id}/notes.md must be a regular file.")
        with suppress(FileExistsError):
            notes.touch(exist_ok=False)
        atomic_write_bytes(record, _record_bytes(guardian))

    def edit_guardian(self, guardian: str, edit: Callable[[Guardian], Guardian]) -> Guardian:
        while True:
            previous = self.read_guardian(guardian)
            if previous is None:
                raise ValueError(f"{guardian}/guardian.json is missing.")
            updated = edit(previous)
            if updated.id != guardian:
                raise ValueError("The Guardian ID cannot be changed.")
            if updated == previous:
                return updated
            try:
                _save_edit(
                    self._record(guardian),
                    _record_bytes(updated),
                    lambda previous=previous: self.read_guardian(guardian) == previous,
                    "The Guardian name or duties changed meanwhile.",
                )
            except FileChangedError:
                continue
            return updated

    def _read_text(self, guardian: str, field: GuardianTextField) -> str | None:
        profile = self.guardian_profile(guardian)
        if not profile.is_file():
            problem = "is a directory" if profile.is_dir() else "is missing"
            raise ValueError(f"{guardian}/profile.md {problem}.")
        path = profile.with_name(field)
        if not owner_path_safe(path, self.home):
            raise ValueError(f"{guardian}/{field} must be free of links.")

        def read() -> str:
            if not stat.S_ISREG(path.stat().st_mode):
                raise ValueError(f"{guardian}/{field} must be a regular file.")
            return path.read_bytes().decode("utf-8")

        try:
            return retry_busy(read)
        except FileNotFoundError:
            if field == "notes.md" and profile.is_file():
                return None
            raise ValueError(f"{guardian}/profile.md is missing.") from None
        except UnicodeError:
            raise ValueError(f"{guardian}/{field} must be UTF-8 text.") from None

    def read_guardian_text(self, guardian: str, field: GuardianTextField) -> GuardianText:
        raw = self._read_text(guardian, field)
        if raw is None:
            return GuardianText("", None)
        return GuardianText(_editable_text(raw), text_tag(raw))

    def save_guardian_text(self, guardian: str, field: GuardianTextField, text: str, *, tag: str | None) -> None:
        raw = self._read_text(guardian, field)
        current_tag = text_tag(raw) if raw is not None else None
        changed = f"{guardian}/{field} changed meanwhile."
        if current_tag != tag:
            raise FileChangedError(changed)
        if _editable_text(raw or "") == text:
            return
        path = self.guardian_profile(guardian).with_name(field)
        original = raw or ""
        format = TextFormat("utf-8", BOM_UTF8 if original.startswith("\ufeff") else b"", "\r\n" if "\r\n" in original else "\n")
        _save_edit(path, encode_text(text, format, normalize_newlines=True), lambda: self._read_text(guardian, field) == raw, changed)

    def guardian_channel_links(self, guardian: str) -> list[str]:
        check_guardian_id(guardian)
        settings = _settings_io.load_or_empty(self.home, references=False)
        return [channel.id for channel in settings.channels if channel.guardian == guardian]

    def delete_guardian(self, guardian: str, sessions: SessionStore, *, remove_channel: Callable[[str], str]) -> str:
        check_guardian_id(guardian)
        folder = self.guardians_folder() / guardian
        if not owner_path_safe(folder, self.home) or (folder.exists() and not folder.is_dir()):
            raise ValueError(f"Guardian {guardian} needs a regular folder without links.")
        if not folder.is_dir():
            return f"skip: Guardian {guardian} (already done)"
        links = self.guardian_channel_links(guardian)
        for link in links:
            remove_channel(link)

        owned = [session for session in sessions.list_sessions(lambda _: None) if session.guardian == guardian]
        for session in owned:
            sessions.delete_session(session.id)

        if not owner_path_safe(folder, self.home):
            raise ValueError(f"{guardian} needs a regular folder without links.")
        try:
            # Keep the profile until the rest is gone so a repeat can find the Guardian.
            removed = clear_folder(folder, last="profile.md")
        except FolderEntryBusyError as error:
            raise ValueError(str(error)) from None
        if not links and not owned and not removed:
            return f"skip: Guardian {guardian} (already done)"
        return f"deleted: Guardian {guardian}"

    @property
    def _root(self) -> Path:
        return self.home / ".legion" / "guardians"

    def guardians_folder(self) -> Path:
        folder = self._root
        if not owner_path_safe(folder, self.home):
            raise ValueError("guardians is a link; use a real folder")
        return folder

    def guardian_profile(self, guardian: str) -> Path:
        profile = self.files(guardian, check_folder=True).profile
        if not owner_path_safe(profile, self.home):
            raise ValueError(f"{guardian}/profile.md is linked; use a real Guardian folder and profile")
        return profile

    def new_guardian_id(self, name: str) -> str:
        words = [re.sub(r"[^a-z0-9-]", "", word) for word in name.lower().split()]
        base = re.sub(r"^[^a-z]+", "", "-".join(filter(None, words))) or "guardian"
        guardian = base
        suffix = 2
        folder = self.guardians_folder()
        while os.path.lexists(folder / guardian):
            guardian = f"{base}-{suffix}"
            suffix += 1
        return guardian

    def choose(self, choice: GuardianChoice) -> None:
        self.check_choice(choice.id, choice.profile)
        if choice.identity is None:
            self.require_identity(choice.id)

    def check_choice(self, guardian: str, profile: str | None) -> None:
        path = self.guardian_profile(guardian)
        if profile is not None and os.path.lexists(path.parent):
            raise OverseerError(f"{guardian} already exists; run legion again")
        if profile is None and not path.is_file():
            raise OverseerError(f"Guardian {guardian} does not exist")

    def read_identity(self, guardian: str, *, profile: str | None = None) -> Guardian | None:
        self.check_choice(guardian, profile)
        try:
            return self.read_guardian(guardian)
        except ValueError as error:
            raise OverseerError(problem_line(finding(str(error), GUARDIAN_RECORD_FIX))) from None

    def require_identity(self, guardian: str) -> None:
        if self.read_identity(guardian) is None:
            raise self.missing_identity(guardian)

    @staticmethod
    def missing_identity(guardian: str) -> OverseerError:
        return OverseerError(f"Guardian {guardian} needs a name and duty. Run legion --guardian {guardian} in a terminal.")

    def guardian_name(self, guardian: str) -> str:
        try:
            if identity := self.read_guardian(guardian):
                return identity.name
            profile = self.guardian_profile(guardian)
            if profile.is_file():
                for line in profile.read_text(encoding="utf-8").splitlines():
                    if line.startswith("# ") and (name := line[2:].strip()):
                        return name
        except (OSError, ValueError):
            pass
        return guardian
