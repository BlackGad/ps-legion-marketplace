# The one reader and writer of the owner's personalisation.json for verbs that change it.

import json
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path

from filelock import FileLock, Timeout

from legion.core import _validate
from legion.core._atomic_write import AtomicWriteError, atomic_write_bytes
from legion.core._backup import backup_folder, backup_path
from legion.core._home import owner_path_safe, settings_path
from legion.core._settings_models import PersonalisationSettings
from legion.core._text import decode_text

SCHEMA_URL = "https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/plugins/legion/schemas/personalisation.schema.json"
EMPTY = '{"schemaVersion":1,"agents":[]}'
LAST_GOOD = "personalisation.last-good.json"


class SettingsError(Exception):
    pass


@dataclass(frozen=True)
class SettingsRepair:
    original: bytes
    replacement: bytes
    settings: PersonalisationSettings
    reason: str
    restores_copy: bool


def missing_settings_message(path: Path | str) -> str:
    return f'No legion settings yet at "{path}". Run legion account add <tool> to add an account.'


@contextmanager
def writer(home: Path, *, require_existing: bool = True, wait: bool = True) -> Iterator[None]:
    try:
        path = settings_path(home).resolve()
        if require_existing and not path.is_file():
            raise SettingsError(missing_settings_message(settings_path(home)))
        path.parent.mkdir(parents=True, exist_ok=True)
        with FileLock(str(path) + ".lock", timeout=30 if wait else 0):
            yield
    except Timeout:
        raise SettingsError("legion settings are busy; another legion command is still running") from None
    except OSError as error:
        raise SettingsError(" ".join(str(error).split())) from None


def load(home: Path) -> PersonalisationSettings:
    return _load(home, references=True)


def load_unchecked(home: Path) -> PersonalisationSettings:
    # Check the shape without resolving account and worker references.
    return _load(home, references=False)


def _load(home: Path, *, references: bool) -> PersonalisationSettings:
    path = settings_path(home)
    if not path.exists():
        raise SettingsError(missing_settings_message(path))
    try:
        text = _validate.read_text(path)
    except (OSError, ValueError) as error:
        raise SettingsError(" ".join(str(error).split())) from None
    settings, problems = _validate.check_text(PersonalisationSettings, text, references=references)
    if problems or settings is None:
        raise SettingsError("; ".join(_validate.problem_line(problem) for problem in problems))
    return settings


# Adding the first account starts from empty settings.
def load_or_empty(home: Path, *, references: bool = True) -> PersonalisationSettings:
    if not settings_path(home).exists():
        return PersonalisationSettings.model_validate_json(EMPTY)
    return _load(home, references=references)


def _retired_document(path: Path) -> _validate.PersonalisationDocument | None:
    try:
        if not path.is_file():
            return None
        document = _validate.personalisation_data(path.read_bytes())
    except _validate.DuplicateKeyError:
        raise SettingsError("personalisation.json: duplicate key in a JSON object") from None
    except (FileNotFoundError, ValueError, RecursionError):
        return None
    return document if document.retired else None


def _copy_for_backup(home: Path, path: Path, original: bytes) -> Path | None:
    try:
        if not owner_file(path, home):
            return None
        destination = backup_path(home, path.name)
        atomic_write_bytes(destination, original, keep_mode=False)
        return destination
    except OSError:
        return None


def owner_file(path: Path, home: Path) -> bool:
    return owner_path_safe(path, home) and path.is_file() and path.stat().st_nlink == 1


def _keep_last_good(home: Path, path: Path, original: bytes | None = None) -> None:
    with suppress(OSError, ValueError):
        if owner_file(path, home):
            data = path.read_bytes() if original is None else original
            settings, problems = _validate.check_text(PersonalisationSettings, decode_text(data)[0])
            if settings is not None and not problems:
                destination = backup_folder(home) / LAST_GOOD
                if owner_path_safe(destination, home):
                    atomic_write_bytes(destination, data, keep_mode=False)


def read_repair(home: Path) -> SettingsRepair | None:
    path = settings_path(home)
    try:
        if not owner_file(path, home):
            return None
        original = path.read_bytes()
    except OSError:
        return None
    try:
        _, problems = _validate.check_text(PersonalisationSettings, decode_text(original)[0], references=False, name_unknown=True)
    except UnicodeError:
        reason = "the file has an unreadable text encoding"
    else:
        if not problems:
            return None
        reason = ". ".join(problem["problem"].removeprefix("personalisation.json").lstrip(": ").rstrip(".") for problem in problems)
    copy = home / ".legion" / "backup" / LAST_GOOD
    with suppress(OSError, ValueError):
        if owner_file(copy, home):
            data = copy.read_bytes()
            text = decode_text(data)[0]
            settings, problems = _validate.check_text(PersonalisationSettings, text)
            if settings is not None and (not problems or problems == [_validate.DESCRIPTOR_PROBLEM]):
                document = _validate.personalisation_data(text)
                replacement = (json.dumps(document.data, indent=2) + "\n").encode() if document.retired else data
                return SettingsRepair(original, replacement, settings, reason, restores_copy=True)
    return SettingsRepair(original, (EMPTY + "\n").encode(), PersonalisationSettings.model_validate_json(EMPTY), reason, restores_copy=False)


def restore(home: Path, repair: SettingsRepair) -> str:
    path = settings_path(home)
    if not owner_file(path, home):
        raise SettingsError("The settings file changed. Run legion install again to review the repair.")
    with writer(home, wait=False):

        def unchanged() -> bool:
            return owner_file(path, home) and path.read_bytes() == repair.original

        if not unchanged():
            raise SettingsError("The settings file changed. Run legion install again to review the repair.")
        if (backup := _copy_for_backup(home, path, repair.original)) is None:
            raise SettingsError("Could not keep a copy of the damaged settings in ~/.legion/backup.")
        _replace(path, repair.replacement, unchanged, backup=backup)
    result = "restored the last good settings" if repair.restores_copy else "started with new default settings"
    return f"{result} and kept the damaged file"


def repair_home(home: Path, *, require_valid_settings: bool = False) -> tuple[str, ...]:
    path = settings_path(home)
    try:
        if not owner_path_safe(path, home) or _retired_document(path) is None:
            return ()
        with writer(home, wait=False):
            if (document := _retired_document(path)) is None:
                return ()
            text = json.dumps(document.data, indent=2) + "\n"
            if require_valid_settings and _validate.check_text(PersonalisationSettings, text, references=False)[1]:
                return ()
            if (backup := _copy_for_backup(home, path, document.original)) is None:
                return ()
            _replace(path, text.encode(), lambda: owner_path_safe(path, home) and path.read_bytes() == document.original, backup=backup, keep_mode=True)
            _keep_last_good(home, path, document.original)
            return tuple(_validate.RETIRED_SETTINGS[name] for name in document.retired)
    except (SettingsError, OSError, RuntimeError):
        return ()


# None while the settings are missing or unreadable, so nothing is deleted on a guess.
def finished_letter_days(home: Path) -> int | None:
    try:
        return load_unchecked(home).finished_letter_days
    except (SettingsError, OSError):
        return None


# Checks first, then a temp file beside the settings replaces them, so a failed write leaves the old file.
def save_locked(home: Path, settings: PersonalisationSettings) -> None:
    if settings.schema_uri is not None:
        settings = settings.model_copy(update={"schema_uri": SCHEMA_URL})
    issues = _validate.settings_issues(settings)
    if issues:
        raise SettingsError("; ".join(issues))
    text = settings.model_dump_json(by_alias=True, exclude_none=True, indent=2) + "\n"
    source = settings_path(home)
    if (document := _retired_document(source)) is None:
        _keep_last_good(home, source)
        _replace(source.resolve(), text.encode())
        return
    if (backup := _copy_for_backup(home, source, document.original)) is None:
        text = json.dumps(json.loads(text) | document.retired, indent=2) + "\n"
        _keep_last_good(home, source, document.original)
        _replace(source.resolve(), text.encode(), lambda: source.read_bytes() == document.original)
        return
    _replace(source, text.encode(), lambda: owner_path_safe(source, home) and source.read_bytes() == document.original, backup=backup, keep_mode=True)
    _keep_last_good(home, source, document.original)
    for name in document.retired:
        print(_validate.RETIRED_SETTINGS[name], file=sys.stderr)


def _replace(path: Path, data: bytes, verify: Callable[[], bool] | None = None, *, backup: Path | None = None, keep_mode: bool = False) -> None:
    try:
        atomic_write_bytes(path, data, keep_mode=keep_mode, verify=verify)
    except BaseException as error:
        if backup is not None:
            with suppress(OSError):
                backup.unlink(missing_ok=True)
        if not isinstance(error, AtomicWriteError):
            raise
        if error.replacing and getattr(error.failure, "winerror", None) in (5, 32):
            message = "legion settings are in use by another program; close it and run the command again"
        else:
            message = " ".join(str(error.failure).split())
        if error.cleanup_failure is not None:
            detail = " ".join(str(error.cleanup_failure).split())
            message = f"{message}; cleanup failed: {detail}" if message else f"cleanup failed: {detail}"
        raise SettingsError(message) from None
