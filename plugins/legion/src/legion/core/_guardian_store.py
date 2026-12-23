import json
import stat
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory

from legion.core._atomic_write import atomic_write_bytes
from legion.core._guardian import Guardian
from legion.core._home import (
    check_guardian_id,
    guardian_profile,
    guardians_folder,
    is_reparse,
    owner_path_safe,
)


def guardian_notes(home: Path, guardian: str) -> Path:
    check_guardian_id(guardian)
    return guardians_folder(home) / guardian / "notes.md"


def _record(home: Path, guardian: str) -> Path:
    path = guardian_notes(home, guardian).with_name("guardian.json")
    if not owner_path_safe(path, home):
        raise ValueError(f"{guardian}/guardian.json is linked. Use a regular file.")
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
        raise ValueError(f"{guardian}/guardian.json is unreadable. Restore a valid Guardian file.") from None
    except ValueError as error:
        raise ValueError(f"{guardian}/guardian.json is invalid. {error}") from None


def list_guardians(home: Path, *, issues: list[str] | None = None) -> dict[str, Guardian | None]:
    try:
        entries = sorted(guardians_folder(home).iterdir())
    except FileNotFoundError:
        return {}
    guardians: dict[str, Guardian | None] = {}
    for entry in entries:
        try:
            if not is_reparse(entry) and not entry.is_dir():
                continue
            profile = guardian_profile(home, entry.name)
            if not profile.is_file():
                problem = "is a directory" if profile.is_dir() else "is missing"
                raise ValueError(f"{entry.name}/profile.md {problem}")
            guardians[entry.name] = read_guardian(home, entry.name)
        except (OSError, ValueError) as error:
            if issues is not None:
                issues.append(str(error))
    return guardians


def _record_bytes(guardian: Guardian) -> bytes:
    data = {"name": guardian.name, "duties": guardian.duties}
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def create_guardian(home: Path, guardian: Guardian, text: str) -> Path:
    profile = guardian_profile(home, guardian.id)
    root = profile.parent.parent
    root.mkdir(parents=True, exist_ok=True)
    if profile.parent.exists():
        raise ValueError(f"{guardian.id} already exists")
    with TemporaryDirectory(prefix=".guardian-", dir=root.parent) as temp:
        folder = Path(temp) / guardian.id
        folder.mkdir()
        (folder / "profile.md").write_text(text, encoding="utf-8", newline="\n")
        (folder / "notes.md").touch()
        (folder / "guardian.json").write_bytes(_record_bytes(guardian))
        folder.rename(profile.parent)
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
    if record.is_file() and read_guardian(home, guardian.id) == guardian:
        return
    atomic_write_bytes(record, _record_bytes(guardian))
