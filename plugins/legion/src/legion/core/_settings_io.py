# The one reader and writer of the owner's personalisation.json for verbs that change it.

import json
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from tempfile import NamedTemporaryFile

from filelock import FileLock, Timeout

from legion.core import _validate
from legion.core._atomic_write import AtomicWriteError, FileChangedError, atomic_write_bytes
from legion.core._home import settings_path
from legion.core._settings_models import PersonalisationSettings
from legion.core._text import decode_text, encode_text

SCHEMA_URL = "https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/plugins/legion/schemas/personalisation.schema.json"
EMPTY = '{"schemaVersion":1,"agents":[]}'
CHANNELS_REMOVED = "Legion removed the old channel settings and kept a copy. To connect Telegram again, open Channels."
CHANNELS_WRITE_FAILED = "Legion could not remove the old channel settings. Check that Legion can write to its settings folder, then try again."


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


def _skip_json_space(text: str, position: int) -> int:
    while text[position] in " \t\r\n":
        position += 1
    return position


def _without_channels(text: str) -> str | None:
    decoder = json.JSONDecoder(object_pairs_hook=_validate.unique_json_keys)
    data = decoder.decode(text)
    if not isinstance(data, dict) or "channels" not in data:
        return None
    # The document is valid JSON. Find the top-level entry without reformatting the other settings.
    opening = separator = text.index("{")
    while True:
        key, key_end = decoder.raw_decode(text, _skip_json_space(text, separator + 1))
        colon = _skip_json_space(text, key_end)
        _, value_end = decoder.raw_decode(text, _skip_json_space(text, colon + 1))
        following = _skip_json_space(text, value_end)
        if key == "channels":
            if text[following] == ",":
                return text[: separator + 1] + text[following + 1 :]
            return text[: max(opening + 1, separator)] + text[value_end:]
        separator = following


def _keep_settings_copy(path: Path, original: bytes) -> None:
    copy = None
    try:
        with NamedTemporaryFile("wb", dir=path.parent, prefix=f"{path.name}.before-channels-", suffix=".bak", delete=False) as stream:
            copy = Path(stream.name)
            stream.write(original)
            stream.flush()
            os.fsync(stream.fileno())
    except OSError:
        if copy is not None:
            with suppress(OSError):
                copy.unlink()
        raise


# Remove the retired setting on owner entry points, before reading settings.
def remove_retired_channels(home: Path) -> bool:
    while True:
        try:
            path = settings_path(home).resolve()
            if not path.is_file():
                return False
            original = path.read_bytes()
        except (OSError, RuntimeError):
            return False  # Leave unreadable settings to the usual diagnostics.
        try:
            text, format = decode_text(original)
            replacement = _without_channels(text)
        except (ValueError, RecursionError):
            return False
        if replacement is None:
            return False

        def unchanged(path: Path = path, original: bytes = original) -> bool:
            try:
                return path.is_file() and path.read_bytes() == original
            except FileNotFoundError:
                return False

        try:
            _keep_settings_copy(path, original)
            atomic_write_bytes(path, encode_text(replacement, format), verify=unchanged)
        except AtomicWriteError as error:
            if isinstance(error.failure, FileChangedError) and error.cleanup_failure is None:
                continue
            raise SettingsError(CHANNELS_WRITE_FAILED) from None
        except OSError:
            raise SettingsError(CHANNELS_WRITE_FAILED) from None
        return True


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
    path = settings_path(home).resolve()
    try:
        atomic_write_bytes(path, text.encode("utf-8"), keep_mode=False, verify=verify)
    except AtomicWriteError as error:
        if error.replacing and getattr(error.failure, "winerror", None) in (5, 32):
            message = "legion settings are in use by another program; close it and run the command again"
        else:
            message = " ".join(str(error.failure).split())
        if error.cleanup_failure is not None:
            detail = " ".join(str(error.cleanup_failure).split())
            message = f"{message}; cleanup failed: {detail}" if message else f"cleanup failed: {detail}"
        raise SettingsError(message) from None
