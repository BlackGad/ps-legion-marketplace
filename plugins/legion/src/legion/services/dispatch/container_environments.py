# Named source snapshots and owner approval records. Docker evidence is supplied by the caller.

import hashlib
import json
import os
import re
import stat
import unicodedata
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)
from pydantic.alias_generators import to_camel

from legion.core import _home, _settings_io
from legion.core._atomic_write import atomic_write_bytes
from legion.core._settings_models import NAME_PATTERN
from legion.services.dispatch import _security
from legion.services.dispatch._contained import local_endpoint

SourceKind = Literal["dockerfile", "image"]
_DIGEST = r"sha256:[0-9a-f]{64}"
_COMPONENT = r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*"
_REGISTRY = r"(?:[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*|\[[0-9A-Fa-f:]+\])(?::[0-9]+)?"
_IMAGE_REFERENCE = re.compile(rf"((?:{_REGISTRY}/)?(?:{_COMPONENT}/)*{_COMPONENT})(?::[A-Za-z0-9_][A-Za-z0-9_.-]{{0,127}})?@{_DIGEST}")
_BAD_IMAGE = "The image file must contain one image reference pinned by sha256 digest."
_PRIVATE = "The container approval folder must be private and outside exposed folders."
_ENV_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# Also reserve the controls removed by launch_environment and member_environment.
_RESERVED = frozenset(
    {
        "HOME",
        "USER",
        "LOGNAME",
        "PATH",
        "PATHEXT",
        "SHELL",
        "PWD",
        "OLDPWD",
        "CDPATH",
        "IFS",
        "ENV",
        "BASH_ENV",
        "BASHOPTS",
        "SHELLOPTS",
        "ZDOTDIR",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "SYSTEMROOT",
        "WINDIR",
        "COMSPEC",
        "TEMP",
        "VIRTUAL_ENV",
        "__PYVENV_LAUNCHER__",
        "NODE_OPTIONS",
        "NODE_PATH",
        "NPM_CONFIG_USERCONFIG",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "FTP_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
        "CLAUDECODE",
        "CLAUDE_CONFIG_DIR",
        "CODEX_HOME",
        "CODEX_THREAD_ID",
        "OPENAI_BASE_URL",
        "ANTHROPIC_BASE_URL",
        "BUN_OPTIONS",
    }
)
_RESERVED_PREFIXES = (
    "LEGION_",
    "TMP",
    "LD_",
    "DYLD_",
    "PYTHON",
    "DOCKER_",
    "BUILDKIT_",
    "BUILDX_",
    "BASH_FUNC_",
    "XDG_",
    "UV_",
    "GIT_CONFIG_",
    "CLAUDE_CODE_",
)
RUNTIME_GRANT_LIMIT = 64 * 1024
_OVERSIZED = "Runtime secrets exceed the 64 KiB start limit."
_BAD_PAYLOAD = "Could not deliver the granted runtime secrets; the member was not started."


class ContainerEnvironmentError(ValueError):
    pass


class MissingSourceError(ContainerEnvironmentError):
    pass


def _relock(name: str) -> ContainerEnvironmentError:
    return ContainerEnvironmentError(f"Review {name} and run legion container lock {name} again.")


def _validate_name(name: str) -> None:
    if not re.fullmatch(NAME_PATTERN, name) or PureWindowsPath(name).is_reserved():
        raise ContainerEnvironmentError("Use a lowercase container name starting with a letter.")


def source_directory(repo: Path, name: str) -> Path:
    _validate_name(name)
    return _home.resolve_directory(repo) / ".legion" / "containers" / name


def _normalized(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def _source_stat(path: Path) -> os.stat_result:
    info = path.lstat()
    if _home.is_reparse_stat(info):
        raise ValueError
    return info


def _identity(info: os.stat_result) -> tuple[int, ...]:
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_nlink)


def _file_chunks(path: Path, root: Path, info: os.stat_result) -> Iterator[bytes]:
    # The opened object must be the same single-link regular file we checked in the checkout.
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not _home.owner_path_safe(path, root):
        raise ValueError
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        expected = _identity(info)
        opened = os.fstat(stream.fileno())
        if _identity(opened) != expected or not _home.owner_path_safe(path, root):
            raise ValueError
        remaining = info.st_size
        while chunk := stream.read(min(remaining + 1, 1024 * 1024)):
            remaining -= len(chunk)
            if remaining < 0:
                raise ValueError
            yield chunk
        current = os.fstat(stream.fileno())
        # Windows path and handle stats can disagree about ctime. Compare handle ctime only to itself.
        if remaining or _identity(current) != expected or current.st_ctime_ns != opened.st_ctime_ns or not _home.owner_path_safe(path, root):
            raise ValueError
        if _identity(_source_stat(path)) != expected:
            raise ValueError


@dataclass(frozen=True)
class ContextEntry:
    path: str
    mode: int
    data: bytes | None  # None denotes a directory, including an empty one.


@dataclass(frozen=True)
class SourceSnapshot:
    kind: SourceKind
    source_hash: str
    entries: tuple[ContextEntry, ...] = ()
    image_reference: str | None = None


def _context_entries(folder: Path, root: Path) -> Iterator[tuple[str, os.stat_result]]:
    pending = [folder]
    while pending:
        directory = pending.pop()
        if not _home.owner_path_safe(directory, root):
            raise ValueError
        names: set[str] = set()
        for child in directory.iterdir():
            name = child.name
            normalized = _normalized(name)
            if normalized in names or name.endswith((".", " ")) or any(char in '<>:"\\|?*' or ord(char) < 32 for char in name) or PureWindowsPath(name).is_reserved():
                raise ValueError
            names.add(normalized)
            info = _source_stat(child)
            if stat.S_ISDIR(info.st_mode):
                pending.append(child)
            elif not stat.S_ISREG(info.st_mode):
                raise ValueError
            yield child.relative_to(folder).as_posix(), info


def _dockerfile_snapshot(folder: Path, root: Path, *, capture: bool) -> SourceSnapshot:
    digest = hashlib.sha256()

    def frame(data: bytes) -> None:
        digest.update(len(data).to_bytes(8))
        digest.update(data)

    frame(b"dockerfile")
    entries: list[ContextEntry] = []
    context = dict(_context_entries(folder, root))
    if "Dockerfile" not in context or not stat.S_ISREG(context["Dockerfile"].st_mode) or "image" in context:
        raise ValueError
    for relative, info in sorted(context.items()):
        directory = stat.S_ISDIR(info.st_mode)
        mode = stat.S_IMODE(info.st_mode)
        # Use explicit Linux context modes for files from Windows, which has no execute bit.
        if os.name == "nt":
            mode = 0o755 if directory else (0o644 if mode & stat.S_IWUSR else 0o444)
        frame(relative.encode("utf-8"))
        frame(b"directory" if directory else b"file")
        frame(mode.to_bytes(2))
        data = None
        if not directory:
            digest.update(info.st_size.to_bytes(8))
            chunks = bytearray()
            for chunk in _file_chunks(folder / relative, root, info):
                digest.update(chunk)
                if capture:
                    chunks.extend(chunk)
            if capture:
                data = bytes(chunks)
        if capture:
            entries.append(ContextEntry(relative, mode, data))
    return SourceSnapshot("dockerfile", f"sha256:{digest.hexdigest()}", tuple(entries))


def _image_snapshot(path: Path, root: Path, info: os.stat_result) -> SourceSnapshot:
    if info.st_size > 512:
        raise ContainerEnvironmentError(_BAD_IMAGE)
    raw = b"".join(_file_chunks(path, root, info))
    try:
        line = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ContainerEnvironmentError(_BAD_IMAGE) from None
    reference = line.removesuffix("\r\n") if line.endswith("\r\n") else line.removesuffix("\n")
    match = _IMAGE_REFERENCE.fullmatch(reference)
    if match is None or len(match[1]) > 255:
        raise ContainerEnvironmentError(_BAD_IMAGE)
    framed = b"".join(len(data).to_bytes(8) + data for data in (b"image", b"image", raw))
    return SourceSnapshot("image", f"sha256:{hashlib.sha256(framed).hexdigest()}", image_reference=reference)


def capture_source(repo: Path, name: str, *, capture: bool = True) -> SourceSnapshot:
    try:
        folder = source_directory(repo, name)
        root = folder.parents[2]
        for path in (folder.parent.parent, folder.parent, folder):
            try:
                mode = _source_stat(path).st_mode
            except FileNotFoundError:
                raise MissingSourceError(f"This repository has no container environment {name}.") from None
            if not stat.S_ISDIR(mode):
                raise ValueError
        selectors = [path for path in folder.iterdir() if _normalized(path.name) in ("dockerfile", "image")]
        if any(path.name not in ("Dockerfile", "image") for path in selectors):
            raise ValueError
        if len(selectors) != 1:
            raise ContainerEnvironmentError(f"Provide exactly one Dockerfile or image in .legion/containers/{name}/.")
        (selector,) = selectors
        info = _source_stat(selector)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError
        if selector.name == "image":
            return _image_snapshot(selector, root, info)
        return _dockerfile_snapshot(folder, root, capture=capture)
    except ContainerEnvironmentError:
        raise
    except (OSError, ValueError, RuntimeError):
        raise ContainerEnvironmentError(f"Cannot safely read the build context for {name}; check its files and links.") from None


def canonical_grants(build: Iterable[str], runtime: Iterable[str], *, source_kind: SourceKind) -> tuple[tuple[str, ...], tuple[str, ...]]:
    seen: dict[str, str] = {}
    phases: list[tuple[str, ...]] = []
    for phase in (build, runtime):
        names: set[str] = set()
        for name in phase:
            if not isinstance(name, str) or not _ENV_IDENTIFIER.fullmatch(name):
                raise ContainerEnvironmentError("Use a portable environment variable name for each secret.")
            upper = name.upper()
            if upper in _RESERVED or upper.startswith(_RESERVED_PREFIXES):
                raise ContainerEnvironmentError(f"Secret name {name} is reserved for launch controls.")
            if seen.setdefault(upper, name) != name:
                raise ContainerEnvironmentError("Secret names differ only by case.")
            names.add(name)
        phases.append(tuple(sorted(names)))
    build_names, runtime_names = phases
    if build_names and source_kind != "dockerfile":
        raise ContainerEnvironmentError("Build secrets require a Dockerfile source.")
    return build_names, runtime_names


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def encode_runtime_grants(values: Mapping[str, str]) -> bytes:
    _, names = canonical_grants((), values, source_kind="dockerfile")
    if any(not isinstance(value, str) or "\0" in value for value in values.values()):
        raise ContainerEnvironmentError(_BAD_PAYLOAD)
    if sum(len(name) + len(values[name]) for name in names) > RUNTIME_GRANT_LIMIT:
        raise ContainerEnvironmentError(_OVERSIZED)
    try:
        encoded = json.dumps({name: values[name] for name in names}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except UnicodeError:
        raise ContainerEnvironmentError(_BAD_PAYLOAD) from None
    if len(encoded) > RUNTIME_GRANT_LIMIT:
        raise ContainerEnvironmentError(_OVERSIZED)
    return encoded


def decode_runtime_grants(payload: bytes) -> dict[str, str]:
    if len(payload) > RUNTIME_GRANT_LIMIT:
        raise ContainerEnvironmentError(_OVERSIZED)
    try:
        raw = json.loads(payload.decode("utf-8"), object_pairs_hook=_unique_object)
    except (ValueError, RecursionError):
        raise ContainerEnvironmentError(_BAD_PAYLOAD) from None
    if not isinstance(raw, dict):
        raise ContainerEnvironmentError(_BAD_PAYLOAD)
    values: dict[str, str] = {}
    for name, value in raw.items():
        if not isinstance(value, str):
            raise ContainerEnvironmentError(_BAD_PAYLOAD)
        values[name] = value
    encode_runtime_grants(values)
    return values


class LockRecord(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, strict=True, frozen=True, extra="forbid", hide_input_in_errors=True)

    source_kind: SourceKind
    source_hash: str = Field(pattern=rf"^{_DIGEST}$")
    endpoint: str
    engine_id: str = Field(pattern=r"^[A-Za-z0-9._:-]+$")
    platform: str = Field(pattern=r"^linux/[a-z0-9_]+(?:/[a-z0-9]+)?$")
    base_image_id: str = Field(pattern=rf"^{_DIGEST}$")
    build_secrets: tuple[str, ...]
    runtime_secrets: tuple[str, ...]

    @model_validator(mode="after")
    def validate_evidence(self) -> "LockRecord":
        if not self.endpoint.isprintable() or not local_endpoint(self.endpoint):
            raise ValueError("Use a local Docker endpoint.")
        names = canonical_grants(self.build_secrets, self.runtime_secrets, source_kind=self.source_kind)
        if names != (self.build_secrets, self.runtime_secrets):
            raise ValueError("Use canonical grant names.")
        return self


def repository_key(repo: Path) -> str:
    resolved = _home.resolve_directory(repo)
    return hashlib.sha256(os.fsencode(os.path.normcase(str(resolved)))).hexdigest()


def _private_paths(path: Path) -> bool:
    if not _home.owner_path_safe(path, Path(path.anchor)):
        return False
    for entry, kind in ((path.parent.parent, stat.S_ISDIR), (path.parent, stat.S_ISDIR), (path, stat.S_ISREG)):
        try:
            info = entry.lstat()
        except FileNotFoundError:
            continue
        if not kind(info.st_mode) or (os.name != "nt" and (info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077)):
            return False
        if entry == path and info.st_nlink != 1:
            return False
    return True


def lock_path(home: Path, repo: Path, name: str, *, worktree: Path | None = None) -> Path:
    _validate_name(name)
    try:
        path = _home.full_path(_home.container_locks(home) / repository_key(repo) / f"{name}.json")
        if not _private_paths(path):
            raise ValueError
        roots = (repo,) if worktree is None else (repo, worktree)
        _security.check_container_lock_location(home, *roots)
        return path
    except (OSError, ValueError, RuntimeError, _security.SecurityError, _settings_io.SettingsError):
        raise ContainerEnvironmentError(_PRIVATE) from None


def _read_lock(path: Path) -> LockRecord | None:
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return None
    raw = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object)
    if not isinstance(raw, dict) or raw.keys() != {to_camel(name) for name in LockRecord.model_fields}:
        raise ValueError
    return LockRecord.model_validate_json(data)


def load_lock(home: Path, repo: Path, name: str, *, worktree: Path | None = None) -> LockRecord | None:
    path = lock_path(home, repo, name, worktree=worktree)
    try:
        return _read_lock(path)
    except (OSError, ValueError, RecursionError):
        raise _relock(name) from None


def save_lock(home: Path, repo: Path, name: str, record: LockRecord, *, worktree: Path | None = None) -> bool:
    path = lock_path(home, repo, name, worktree=worktree)
    try:
        data = (record.model_dump_json(by_alias=True, indent=2) + "\n").encode("utf-8")
        checked = LockRecord.model_validate_json(data)
        try:
            if _read_lock(path) == checked:
                return False
        except (ValueError, RecursionError):
            # A fresh approval can replace an invalid record at a safe path.
            pass
        store = path.parent.parent
        store.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.parent.mkdir(exist_ok=True, mode=0o700)
        if not _private_paths(path):
            raise OSError
        atomic_write_bytes(path, data, keep_mode=False, verify=lambda: _private_paths(path))
    except (OSError, ValueError):
        raise ContainerEnvironmentError(f"Could not save the lock for {name}.") from None
    return True


def verify_lock(home: Path, repo: Path, name: str, *, endpoint: str, engine_id: str, platform: str, base_image_id: str | None, worktree: Path | None = None) -> LockRecord:
    _validate_name(name)
    try:
        source = capture_source(repo, name, capture=False)
        record = load_lock(home, repo, name, worktree=worktree)
    except MissingSourceError:
        raise
    except ContainerEnvironmentError:
        raise _relock(name) from None
    evidence = (source.kind, source.source_hash, endpoint, engine_id, platform, base_image_id)
    if record is None or evidence != (record.source_kind, record.source_hash, record.endpoint, record.engine_id, record.platform, record.base_image_id):
        raise _relock(name)
    return record
