# The one reader and writer of the owner's personalisation.json for verbs that change it.

import json
import os
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Literal

from filelock import FileLock, Timeout

from legion.core import _validate
from legion.core import _files
from legion.core._backup import backup_folder, backup_path
from legion.core._generated import legion_hint
from legion.core._home import owner_path_safe, settings_path
from legion.core._member_mode import MemberMode
from legion.core._settings_models import PersonalisationSettings
from legion.core._text import decode_text

SCHEMA_URL = "https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/plugins/legion/schemas/personalisation.schema.json"
EMPTY = '{"schemaVersion":1,"agents":[]}'
LAST_GOOD = "personalisation.last-good.json"
DAMAGE_HINT = "Your settings are damaged. Run legion install to put them back."


class SettingsError(Exception):
    pass


class SettingsChoicesError(SettingsError):
    pass


@dataclass(frozen=True)
class SettingsRepair:
    original: bytes | None
    replacement: bytes
    settings: PersonalisationSettings
    reason: str
    kind: Literal["unknown", "copy", "defaults"]
    copy_date: date | None = None
    damaged_copy: bytes | None = None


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
    except UnicodeError:
        if repairable(home, []):
            raise SettingsError(DAMAGE_HINT) from None
        raise SettingsError("personalisation.json has an unreadable text encoding.") from None
    except (OSError, ValueError) as error:
        raise SettingsError(" ".join(str(error).split())) from None
    settings, problems = _validate.check_text(PersonalisationSettings, text, references=references, legion=legion_hint(home))
    if problems or settings is None:
        if settings is None and repairable(home, problems):
            raise SettingsError(DAMAGE_HINT)
        if any("\n" in problem["fix"] for problem in problems):
            raise SettingsChoicesError("\n\n".join(_validate.problem_line(problem) for problem in problems))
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
        document = _validate.personalisation_data(_files.read_bytes(path))
    except _validate.DuplicateKeyError:
        raise SettingsError("personalisation.json: duplicate key in a JSON object") from None
    except (FileNotFoundError, ValueError, RecursionError):
        return None
    return document if document.retired else None


def _copy_for_backup(home: Path, path: Path, original: bytes) -> Path | None:
    try:
        destination = backup_path(home, path.name)
        _files.write_bytes(destination, original, keep_mode=False)
        return destination
    except OSError:
        return None


def owner_file(path: Path, home: Path) -> bool:
    return owner_path_safe(path, home) and path.is_file() and path.stat().st_nlink == 1


def repairable(home: Path, problems: list[_validate.Problem]) -> bool:
    return not _validate.newer_settings(problems) and owner_file(settings_path(home), home)


def _keep_last_good(home: Path, data: bytes, *, preserve_existing: bool = False, damaged_copy: bytes | None = None) -> None:
    with suppress(OSError):
        if owner_file(settings_path(home), home):
            destination = backup_folder(home) / LAST_GOOD

            def unchanged() -> bool:
                return (damaged_copy is None or owner_file(destination, home)) and _files.unchanged(destination, damaged_copy)()

            if preserve_existing and not unchanged():
                return
            if owner_path_safe(destination, home) and (not destination.is_file() or _files.read_bytes(destination) != data):
                _files.write_bytes(destination, data, keep_mode=False, verify=unchanged if preserve_existing else None)


def _remove_unknown(data: object, unknown: list[list[str | int]]) -> bytes | None:
    for path in unknown:
        parent = data
        for part in path[:-1]:
            if isinstance(parent, dict):
                parent = parent.get(part)
            elif isinstance(parent, list) and isinstance(part, int) and 0 <= part < len(parent):
                parent = parent[part]
            else:
                return None
        if not isinstance(parent, dict) or path[-1] not in parent:
            return None
        del parent[path[-1]]
    return (json.dumps(data, indent=2) + "\n").encode()


def read_repair(home: Path) -> SettingsRepair | None:
    path = settings_path(home)
    if not owner_path_safe(path, home):
        return None
    original = None
    reason = "the file is missing"
    if os.path.lexists(path):
        try:
            if not owner_file(path, home):
                return None
            original = _files.read_bytes(path)
        except OSError:
            return None
        unknown: list[list[str | int]] = []
        try:
            text = decode_text(original)[0]
        except UnicodeError:
            reason = "the file has an unreadable text encoding"
        else:
            _, problems = _validate.check_text(PersonalisationSettings, text, references=False, name_unknown=True, unknown=unknown)
            if not problems or _validate.newer_settings(problems):
                return None
            reason = ". ".join(problem["problem"].removeprefix("personalisation.json").lstrip(": ").rstrip(".") for problem in problems)
            if unknown and (replacement := _remove_unknown(_validate.personalisation_data(text).data, unknown)) is not None:
                settings, problems = _validate.check_text(PersonalisationSettings, replacement.decode(), references=False)
                if settings is not None and not problems:
                    names = [_validate.unknown_name(path[-1]) or "a setting that Legion does not know" for path in unknown]
                    return SettingsRepair(original, replacement, settings, ", ".join(names), "unknown")
    copy = home / ".legion" / "backup" / LAST_GOOD
    damaged_copy = None
    with suppress(OSError, ValueError):
        if owner_file(copy, home):
            with _files.open_read(copy) as stream:
                data = stream.read()
                copied = datetime.fromtimestamp(os.fstat(stream.fileno()).st_mtime, UTC).astimezone().date()
            try:
                text = decode_text(data)[0]
            except UnicodeError:
                text = ""  # An unreadable encoding cannot be a usable settings copy.
            settings, problems = _validate.check_text(PersonalisationSettings, text)
            if settings is not None and not problems:
                return SettingsRepair(original, data, settings, reason, "copy", copied)
            if settings is None and not _validate.newer_settings(problems):
                damaged_copy = data
    if original is None:
        return None
    return SettingsRepair(original, (EMPTY + "\n").encode(), PersonalisationSettings.model_validate_json(EMPTY), reason, "defaults", damaged_copy=damaged_copy)


def restore(home: Path, repair: SettingsRepair, *, member_mode: MemberMode | None = None) -> str:
    path = settings_path(home)
    data = repair.replacement
    if repair.kind == "defaults" and member_mode is not None:
        data = (repair.settings.model_copy(update={"member_mode": member_mode}).model_dump_json(by_alias=True, exclude_none=True, indent=2) + "\n").encode()
    with writer(home, require_existing=repair.original is not None, wait=False):

        def unchanged() -> bool:
            if repair.original is None:
                return owner_path_safe(path, home) and _files.unchanged(path, None)()
            return owner_file(path, home) and _files.unchanged(path, repair.original)()

        backup = _copy_for_backup(home, path, repair.original) if repair.original is not None else None
        if repair.original is not None and backup is None:
            raise SettingsError("Could not keep a copy of the damaged settings in ~/.legion/backup.")
        _replace(path, data, unchanged, backup=backup)
        if repair.kind != "unknown" or not _validate.settings_issues(repair.settings):
            _keep_last_good(home, data, preserve_existing=repair.kind == "defaults", damaged_copy=repair.damaged_copy)
    result = {"unknown": "removed unknown settings", "copy": "restored the last good settings", "defaults": "started with new default settings"}[repair.kind]
    return result if repair.original is None else f"{result} and kept the damaged file"


def repair_home(home: Path) -> tuple[str, ...]:
    path = settings_path(home)
    copy = home / ".legion" / "backup" / LAST_GOOD
    try:
        if not owner_file(path, home):
            return ()
        if _retired_document(path) is None:
            if not owner_path_safe(copy, home) or copy.exists():
                return ()
            original = _files.read_bytes(path)
            settings, problems = _validate.check_text(PersonalisationSettings, decode_text(original)[0])
            if settings is not None and not problems:
                with writer(home, wait=False):
                    if not copy.exists() and owner_file(path, home) and _files.read_bytes(path) == original:
                        _keep_last_good(home, original)
            return ()
        with writer(home, wait=False):
            if (document := _retired_document(path)) is None:
                return ()
            text = json.dumps(document.data, indent=2) + "\n"
            settings, problems = _validate.check_text(PersonalisationSettings, text)
            if _validate.newer_settings(problems):
                return ()
            data = text.encode()
            notices = _replace_retired(home, path, document, data)
            if notices and settings is not None and not problems:
                _keep_last_good(home, data)
            return notices
    except (SettingsError, OSError, RuntimeError, ValueError):
        return ()


# None while the settings are missing or unreadable, so nothing is deleted on a guess.
def finished_letter_days(home: Path) -> int | None:
    try:
        return load_unchecked(home).finished_letter_days
    except (SettingsError, OSError):
        return None


def service_port(home: Path) -> int | None:
    try:
        return load_unchecked(home).service_port
    except (SettingsError, OSError):
        return None


# Checks first, then a temp file beside the settings replaces them, so a failed write leaves the old file.
def save_locked(home: Path, settings: PersonalisationSettings, *, removing_account: bool = False) -> None:
    if settings.schema_uri is not None:
        settings = settings.model_copy(update={"schema_uri": SCHEMA_URL})
    issues = _validate.settings_issues(settings)
    blocking = _validate.settings_issues(settings, references=False) if issues and removing_account else issues
    if blocking:
        raise SettingsError("; ".join(blocking))
    text = settings.model_dump_json(by_alias=True, exclude_none=True, indent=2) + "\n"
    data = text.encode()
    source = settings_path(home)
    target = source.resolve()
    original = _files.read_if_present(target)
    document = _retired_document(source)
    creating = document is None and not os.path.lexists(source)
    notices: tuple[str, ...] = ()
    if document is None:
        _replace(target, data, _files.unchanged(target, original))
    elif not (notices := _replace_retired(home, source, document, data)):
        data = (json.dumps(json.loads(text) | document.retired, indent=2) + "\n").encode()
        _replace(target, data, _files.unchanged(target, document.original))
    if not issues:
        _keep_last_good(home, data, preserve_existing=creating)
    for message in notices:
        print(message, file=sys.stderr)


def _replace_retired(home: Path, path: Path, document: _validate.PersonalisationDocument, data: bytes) -> tuple[str, ...]:
    if not owner_file(path, home) or (backup := _copy_for_backup(home, path, document.original)) is None:
        return ()
    _replace(path, data, lambda: owner_path_safe(path, home) and _files.unchanged(path, document.original)(), backup=backup, keep_mode=True)
    return tuple(_validate.RETIRED_SETTINGS[name] for name in document.retired)


def _replace(path: Path, data: bytes, verify: Callable[[], bool] | None = None, *, backup: Path | None = None, keep_mode: bool = False) -> None:
    try:
        _files.write_bytes(path, data, keep_mode=keep_mode, verify=verify)
    except BaseException as error:
        if backup is not None:
            with suppress(OSError):
                _files.delete_file(backup, missing_ok=True)
        if not isinstance(error, OSError):
            raise
        if error.filename2 is not None and getattr(error, "winerror", None) in (5, 32):
            message = "legion settings are in use by another program; close it and run the command again"
        else:
            message = " ".join(str(error).split())
        message = "; ".join([message, *getattr(error, "__notes__", [])])
        raise SettingsError(message) from None
