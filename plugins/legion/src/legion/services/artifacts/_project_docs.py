import os
import re
import stat
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from subprocess import TimeoutExpired
from tempfile import TemporaryDirectory

from legion.core import _files
from legion.core._home import is_reparse, is_reparse_stat
from legion.core._run import TransferLimitError, launch_environment, receive_bytes
from legion.services.artifacts._address import valid_document_path
from legion.services.artifacts._file_kinds import READ_FAILED, size_limit

NO_DOCUMENTS = "No documents are kept in Git here."
DOCUMENTS_FAILED = "The documents could not be read from the last commit."
LFS_POINTER = b"version https://git-lfs.github.com/spec/"
_LIST_LIMIT = 4 * 1024**2
_REF_LIMIT = 1024
_OBJECT_ID = rb"[0-9a-fA-F]{40}(?:[0-9a-fA-F]{24})?"
_BLOB = re.compile(rb"100(?:644|755) blob (" + _OBJECT_ID + rb") +(\S+)")
_BRANCH = re.compile(rb"refs/heads/(?!.*(?:\.\.|@\{))[^\x00-\x20\x7f\\:~^?*\[]+")


def _check_git_folder(git: Path) -> None:
    if is_reparse(git) or not git.is_dir():
        raise OSError
    if any(is_reparse(git / name) for name in ("HEAD", "config", "config.worktree", "packed-refs", "shallow", "objects", "refs", "reftable")):
        raise OSError
    if (git / "commondir").exists(follow_symlinks=False) or (git / "reftable").is_dir():
        raise OSError
    folders = [git / name for name in ("objects", "refs") if (git / name).is_dir()]
    while folders:
        # Git tidies up in the background after a commit, so an entry can be gone by now.
        try:
            entries = list(os.scandir(folders.pop()))
        except FileNotFoundError:
            continue
        for entry in entries:
            try:
                info = entry.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue
            if is_reparse_stat(info):
                raise OSError
            if stat.S_ISDIR(info.st_mode):
                folders.append(Path(entry.path))
    if (git / "objects/info/alternates").exists():
        raise OSError


def _read_ref(path: Path) -> bytes:
    with _files.open_read(path, raw=True) as source:
        data = source.read(_REF_LIMIT + 1)
    if len(data) > _REF_LIMIT:
        raise OSError
    return data.strip()


def _head_commit(git: Path) -> str:
    head = git / "HEAD"
    if not head.is_file():
        raise OSError
    commit = _read_ref(head)
    if commit.startswith(b"ref:"):
        ref = commit[4:].lstrip()
        if not _BRANCH.fullmatch(ref) or any(not part or part.startswith(b".") for part in ref.split(b"/")):
            raise OSError
        loose = git / os.fsdecode(ref)
        try:
            mode = loose.stat().st_mode
            if stat.S_ISDIR(mode) and not any(loose.iterdir()):
                raise FileNotFoundError
            if not stat.S_ISREG(mode):
                raise OSError
            commit = _read_ref(loose)
        except ValueError as error:
            raise OSError from error
        except FileNotFoundError:
            packed = git / "packed-refs"
            if not packed.is_file():
                raise OSError from None
            with _files.open_read(packed) as refs:
                for line in refs:
                    if not line.startswith((b"#", b"^")):
                        candidate, _, name = line.rstrip(b"\r\n").partition(b" ")
                        if name == ref:
                            commit = candidate
                            break
    if not re.fullmatch(_OBJECT_ID, commit):
        raise OSError
    return commit.decode("ascii")


def _git(main: Path, version: str = "", *, limit: int, timeout: int = 10) -> bytes:
    git = main / ".git"
    _check_git_folder(git)
    commit = _head_commit(git)
    args = ["cat-file", "blob", version] if version else ["ls-tree", "-r", "-z", "--long", commit, "--", "docs"]
    environment = {key: value for key, value in launch_environment().items() if not key.upper().startswith("GIT_")}
    environment.update(
        GIT_OBJECT_DIRECTORY=str(git / "objects"),
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_NO_REPLACE_OBJECTS="1",
        GIT_NO_LAZY_FETCH="1",
        GIT_ALLOW_PROTOCOL="",
        GIT_TERMINAL_PROMPT="0",
    )
    command = ["git", "-c", "core.fsmonitor=false", *args]
    with TemporaryDirectory() as folder, BytesIO() as output:
        isolated = Path(folder)
        environment["GIT_DIR"] = folder
        _files.write_text(isolated / "HEAD", "ref: refs/heads/none\n")
        (isolated / "objects").mkdir()
        (isolated / "refs").mkdir()
        sha256 = len(commit) == 64
        config = f"[core]\n\trepositoryformatversion = {int(sha256)}\n\tbare = true\n"
        if sha256:
            config += "[extensions]\n\tobjectformat = sha256\n"
        _files.write_text(isolated / "config", config)
        code, _ = receive_bytes(command, environment, output, limit=limit, timeout=timeout, label="Project documents")
        if code:
            raise OSError
        return output.getvalue()


@dataclass(frozen=True)
class Document:
    path: str
    size: int
    version: str

    def read(self, main: Path, *, download: bool = False) -> tuple[bytes | None, str | None]:
        limit, oversized = size_limit(self.path, download=download)
        if self.size > limit:
            return None, oversized
        try:
            return _git(main, self.version, limit=limit), None
        except TransferLimitError:
            return None, oversized
        except (OSError, TimeoutExpired, UnicodeError):
            return None, READ_FAILED


@dataclass
class ProjectDocuments:
    files: list[Document] = field(default_factory=list)
    message: str = ""
    failed: bool = False

    def file(self, path: str) -> Document:
        if self.failed:
            raise OSError
        for entry in self.files:
            if entry.path == path:
                return entry
        raise FileNotFoundError


def list_documents(main: Path) -> ProjectDocuments:
    try:
        try:
            (main / ".git").lstat()
        except FileNotFoundError:
            return ProjectDocuments(message=NO_DOCUMENTS)
        listing = _git(main, limit=_LIST_LIMIT, timeout=3)
    except (OSError, TimeoutExpired, TransferLimitError, UnicodeError):
        return ProjectDocuments(message=DOCUMENTS_FAILED, failed=True)
    documents = ProjectDocuments()
    for record in listing.split(b"\0"):
        metadata, _, name = record.partition(b"\t")
        match = _BLOB.fullmatch(metadata)
        if match is None or not name.startswith(b"docs/"):
            continue
        version, size = match.groups()
        if not size.isdigit():
            return ProjectDocuments(message=DOCUMENTS_FAILED, failed=True)
        try:
            path = name[5:].decode("utf-8")
        except UnicodeDecodeError:
            continue
        if valid_document_path(path):
            documents.files.append(Document(path, int(size), version.decode("ascii")))
    if not documents.files:
        documents.message = NO_DOCUMENTS
    return documents
