import os
import re
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from subprocess import TimeoutExpired

from legion.core._run import TransferLimitError, launch_environment, receive_bytes
from legion.core._text import decode_text
from legion.services.artifacts._address import valid_document_path
from legion.services.artifacts._file_kinds import (
    FILE_LIMIT,
    FILE_TOO_LARGE,
    NOT_TEXT,
    PAGE_LIMIT,
    READ_FAILED,
    TEXT_LIMIT,
    TOO_LARGE,
    file_kind,
)

NO_DOCUMENTS = "No documents are kept in Git here."
DOCUMENTS_FAILED = "The documents could not be read from the last commit."
LFS_POINTER = b"version https://git-lfs.github.com/spec/"
_LIST_LIMIT = 4 * 1024**2
_BLOB = re.compile(rb"100(?:644|755) blob ([0-9a-f]{40}|[0-9a-f]{64}) +([0-9]+)")


def _git(main: Path, *args: str, limit: int) -> bytes:
    environment = {key: value for key, value in launch_environment().items() if not key.upper().startswith("GIT_")}
    environment.update(
        GIT_DIR=str(main / ".git"),
        GIT_WORK_TREE=str(main),
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_NO_REPLACE_OBJECTS="1",
        GIT_NO_LAZY_FETCH="1",
        GIT_ALLOW_PROTOCOL="",
        GIT_TERMINAL_PROMPT="0",
    )
    command = ["git", "-C", str(main), "-c", "core.fsmonitor=false", *args]
    with BytesIO() as output:
        code, _ = receive_bytes(command, environment, output, limit=limit, timeout=10, label="Project documents")
        if code:
            raise OSError
        return output.getvalue()


@dataclass(frozen=True)
class Document:
    path: str
    size: int
    version: str

    def read(self, main: Path) -> tuple[bytes | None, str | None]:
        kind = file_kind(self.path)
        limit = PAGE_LIMIT if kind == "page" else TEXT_LIMIT if kind in {"text", "markdown"} else FILE_LIMIT
        oversized = TOO_LARGE if limit == TEXT_LIMIT else FILE_TOO_LARGE
        if self.size > limit:
            return None, oversized
        try:
            return _git(main, "cat-file", "blob", self.version, limit=limit), None
        except TransferLimitError:
            return None, oversized
        except (OSError, TimeoutExpired):
            return None, READ_FAILED


@dataclass
class ProjectDocuments:
    files: list[Document] = field(default_factory=list)
    message: str = ""
    unreadable_names: int = 0

    def file(self, path: str) -> Document:
        for entry in self.files:
            if entry.path == path:
                return entry
        raise FileNotFoundError


def list_documents(main: Path) -> ProjectDocuments:
    try:
        if not (main / ".git").exists():
            return ProjectDocuments(message=NO_DOCUMENTS)
        listing = _git(main, "ls-tree", "-r", "-z", "--long", "HEAD", "--", "docs", limit=_LIST_LIMIT)
    except (OSError, TimeoutExpired, TransferLimitError):
        return ProjectDocuments(message=DOCUMENTS_FAILED)
    documents = ProjectDocuments()
    for record in listing.split(b"\0"):
        metadata, _, name = record.partition(b"\t")
        match = _BLOB.fullmatch(metadata)
        if match is None or not name.startswith(b"docs/"):
            continue
        try:
            path = name[5:].decode("utf-8")
        except UnicodeDecodeError:
            documents.unreadable_names += 1
            continue
        if valid_document_path(path):
            version, size = match.groups()
            documents.files.append(Document(path, int(size), version.decode("ascii")))
    if documents.unreadable_names:
        documents.message = DOCUMENTS_FAILED
    elif not documents.files:
        documents.message = NO_DOCUMENTS
    return documents


def document_text(data: bytes) -> tuple[str | None, str | None]:
    if len(data) > TEXT_LIMIT:
        return None, TOO_LARGE
    try:
        value, _ = decode_text(data)
    except UnicodeError:
        return None, NOT_TEXT
    return (None, NOT_TEXT) if "\0" in value else (value, None)
