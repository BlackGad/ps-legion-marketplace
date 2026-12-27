# The one reader and writer of the owner's personalisation.json for verbs that change it.

import json
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from filelock import FileLock, Timeout

from legion.core import _validate
from legion.core._atomic_write import AtomicWriteError, atomic_write_bytes
from legion.core._backup import copy_for_backup
from legion.core._home import owner_path_safe, settings_path
from legion.core._settings_models import PersonalisationSettings
from legion.core._text import decode_text

SCHEMA_URL = "https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/plugins/legion/schemas/personalisation.schema.json"
EMPTY = '{"schemaVersion":1,"agents":[]}'


class SettingsError(Exception):
    pass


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


def _retired_document(path: Path) -> tuple[bytes, dict[str, object], dict[str, object]] | None:
    try:
        if not path.is_file():
            return None
        original = path.read_bytes()
        data, retired = _validate.personalisation_data(decode_text(original)[0])
    except _validate.DuplicateKeyError:
        raise SettingsError("personalisation.json: duplicate key in a JSON object") from None
    except (FileNotFoundError, ValueError, RecursionError):
        return None
    return (original, data, retired) if retired and isinstance(data, dict) else None


def repair_home(home: Path) -> tuple[str, ...]:
    path = settings_path(home)
    try:
        if not owner_path_safe(path, home) or _retired_document(path) is None:
            return ()
        with writer(home, wait=False):
            return _write_locked(home, None, verify=None)
    except (SettingsError, OSError, RuntimeError):
        return ()


# None while the settings are missing or unreadable, so nothing is deleted on a guess.
def finished_letter_days(home: Path) -> int | None:
    try:
        return load_unchecked(home).finished_letter_days
    except (SettingsError, OSError):
        return None


# Checks first, then a temp file beside the settings replaces them, so a failed write leaves the old file.
def save_locked(home: Path, settings: PersonalisationSettings, *, verify: Callable[[], bool] | None = None) -> None:
    if settings.schema_uri is not None:
        settings = settings.model_copy(update={"schema_uri": SCHEMA_URL})
    issues = _validate.settings_issues(settings)
    if issues:
        raise SettingsError("; ".join(issues))
    text = settings.model_dump_json(by_alias=True, exclude_none=True, indent=2) + "\n"
    for message in _write_locked(home, text, verify=verify):
        print(message, file=sys.stderr)


def _write_locked(home: Path, text: str | None, *, verify: Callable[[], bool] | None) -> tuple[str, ...]:
    source = settings_path(home)
    document = _retired_document(source)
    messages: tuple[str, ...] = ()
    if document is not None:
        original, cleaned, retired = document
        try:
            if owner_path_safe(source, home) and source.stat().st_nlink == 1:
                copy_for_backup(home, source, original)
                messages = tuple(_validate.RETIRED_SETTINGS[path] for path in retired)
        except OSError:
            pass
        if text is None and messages:
            text = json.dumps(cleaned, indent=2) + "\n"
        elif text is not None and not messages:
            text = json.dumps(json.loads(text) | retired, indent=2) + "\n"

        def unchanged() -> bool:
            return (verify is None or verify()) and (not messages or owner_path_safe(source, home)) and source.read_bytes() == original

        check = unchanged
    else:
        check = verify
    if text is None:
        return ()
    path = source if messages else source.resolve()
    try:
        atomic_write_bytes(path, text.encode("utf-8"), keep_mode=bool(messages), verify=check)
    except AtomicWriteError as error:
        if error.replacing and getattr(error.failure, "winerror", None) in (5, 32):
            message = "legion settings are in use by another program; close it and run the command again"
        else:
            message = " ".join(str(error.failure).split())
        if error.cleanup_failure is not None:
            detail = " ".join(str(error.cleanup_failure).split())
            message = f"{message}; cleanup failed: {detail}" if message else f"cleanup failed: {detail}"
        raise SettingsError(message) from None
    return messages
