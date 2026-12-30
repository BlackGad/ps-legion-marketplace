import os
import re
import stat
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from subprocess import TimeoutExpired

from legion.core._home import is_reparse, is_reparse_stat
from legion.core._run import TransferLimitError, launch_environment, receive_bytes
from legion.services.artifacts._address import valid_document_path
from legion.services.artifacts._file_kinds import (
    FILE_LIMIT,
    FILE_TOO_LARGE,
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
_REDIRECTED_CONFIG = re.compile(rb'\[\s*include(?:if)?(?=[\s."\]])|\b(?:promisor|partialclone|refstorage)\b', re.IGNORECASE)


def _check_git_folder(git: Path) -> None:
    if is_reparse(git) or not git.is_dir():
        raise OSError
    if any(is_reparse(git / name) for name in ("HEAD", "config", "config.worktree", "packed-refs", "shallow", "objects", "refs", "reftable")):
        raise OSError
    if (git / "commondir").exists(follow_symlinks=False):
        raise OSError
    folders = [git / name for name in ("objects", "refs", "reftable") if (git / name).is_dir()]
    while folders:
        with os.scandir(folders.pop()) as entries:
            for entry in entries:
                info = entry.stat(follow_symlinks=False)
                if is_reparse_stat(info):
                    raise OSError
                if stat.S_ISDIR(info.st_mode):
                    folders.append(Path(entry.path))
    if (git / "objects/info/alternates").exists():
        raise OSError
    for name in ("config", "config.worktree"):
        config = git / name
        if not config.exists():
            continue
        if not stat.S_ISREG(config.lstat().st_mode) or _REDIRECTED_CONFIG.search(config.read_bytes()):
            raise OSError


def _git(main: Path, *args: str, limit: int, timeout: int = 10) -> bytes:
    git = main / ".git"
    _check_git_folder(git)
    environment = {key: value for key, value in launch_environment().items() if not key.upper().startswith("GIT_")}
    environment.update(
        GIT_DIR=str(git),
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
        code, _ = receive_bytes(command, environment, output, limit=limit, timeout=timeout, label="Project documents")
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

    def file(self, path: str) -> Document:
        if self.message == DOCUMENTS_FAILED:
            raise OSError
        for entry in self.files:
            if entry.path == path:
                return entry
        raise FileNotFoundError


def list_documents(main: Path) -> ProjectDocuments:
    try:
        if not (main / ".git").exists(follow_symlinks=False):
            return ProjectDocuments(message=NO_DOCUMENTS)
        listing = _git(main, "ls-tree", "-r", "-z", "--long", "HEAD", "--", "docs", limit=_LIST_LIMIT, timeout=3)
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
            continue
        if valid_document_path(path):
            version, size = match.groups()
            documents.files.append(Document(path, int(size), version.decode("ascii")))
    if not documents.files:
        documents.message = NO_DOCUMENTS
    return documents
