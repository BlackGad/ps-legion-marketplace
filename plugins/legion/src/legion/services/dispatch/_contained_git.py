# Host-side Git exchange for a contained dispatch.

import os
import re
import shutil
import stat
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

from legion.core import _home
from legion.core._atomic_write import atomic_write_bytes
from legion.core._run import hidden_creation_flags
from legion.services.dispatch._journal import DispatchError

RESULT_REF = "refs/heads/legion-result"
RESULT_BUNDLE = "result.bundle"
_MAX_BUNDLE_SIZE = 256 * 1024 * 1024
_GIT_CONFIG_ENV = {"GIT_CONFIG_NOSYSTEM", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM"}


@dataclass(frozen=True)
class Target:
    worktree: Path
    commit: str
    ref: str | None


@dataclass(frozen=True)
class Exchange:
    root: Path

    @property
    def repo(self) -> Path:
        return self.root / "repo"

    @property
    def out(self) -> Path:
        return self.root / "out"


def result_bundle_args(base: str, *, destination: str = f"/work/out/{RESULT_BUNDLE}") -> list[str]:
    # The runner uses these arguments in the guest only when the result ref differs from the admitted SHA.
    return ["bundle", "create", destination, RESULT_REF, f"^{base}"]


def _git_command(folder: Path, *args: str, isolated: bool = False) -> tuple[list[str], dict[str, str]]:
    command = shutil.which("git")
    if command is None:
        raise DispatchError("Git is needed for a contained dispatch")
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_") or key in _GIT_CONFIG_ENV}
    env.update(GIT_ALLOW_PROTOCOL="file", GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1", GIT_TERMINAL_PROMPT="0")
    if isolated:
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_ATTR_NOSYSTEM="1")
    return [command, "-C", str(folder), "--no-optional-locks", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "core.longpaths=true", *args], env


def _git(folder: Path, *args: str, isolated: bool = False, input: str | None = None) -> subprocess.CompletedProcess[str]:
    command, env = _git_command(folder, *args, isolated=isolated)
    try:
        result = subprocess.run(
            command,
            input=input.encode("utf-8", errors="surrogateescape") if input is not None else None,
            stdin=subprocess.DEVNULL if input is None else None,
            capture_output=True,
            env=env,
            timeout=900 if args[0] in ("fetch", "fsck") else 120,
            creationflags=hidden_creation_flags(),
            check=False,
        )
        return subprocess.CompletedProcess(result.args, result.returncode, result.stdout.decode("utf-8", errors="surrogateescape"), result.stderr.decode("utf-8", errors="surrogateescape"))
    except (OSError, subprocess.TimeoutExpired):
        raise DispatchError(f"Git {args[0]} did not finish during the contained exchange") from None


def _checked(folder: Path, *args: str, failure: str, isolated: bool = False, input: str | None = None) -> str:
    result = _git(folder, *args, isolated=isolated, input=input)
    if result.returncode:
        raise DispatchError(failure)
    return result.stdout


def _check_files(worktree: Path, *, isolated: bool = False) -> None:
    failure = "contained dispatch could not check the Git index"
    entries = _checked(worktree, "ls-files", "-v", "--stage", "-z", failure=failure, isolated=isolated).split("\0")
    paths = []
    for entry in filter(None, entries):
        flags, mode, *_ = entry.split(" ", 3)
        if flags != "H" or mode == "160000":
            raise DispatchError("contained dispatch needs a complete index without submodules, skipped or hidden files")
        paths.append(entry.split("\t", 1)[1])
    _check_filters(worktree, "\0".join([*paths, ""]), isolated=isolated)


def _check_filters(worktree: Path, paths: str, *, isolated: bool = False) -> None:
    attrs = _checked(worktree, "check-attr", "--cached", "-z", "--stdin", "filter", failure="could not check contained Git filters", isolated=isolated, input=paths).split("\0")
    if any(value not in ("unspecified", "unset") for value in attrs[2::3]):
        raise DispatchError("contained dispatch needs a checkout without Git filters such as LFS")


def capture(worktree: Path, *, review_commit: str | None = None) -> Target:
    # Admission calls this while holding its repository guard, after the linked-worktree check.
    worktree = _home.resolve_directory(worktree)
    failure = "contained dispatch needs a clean Git worktree at its root"
    top = Path(_checked(worktree, "rev-parse", "--show-toplevel", failure=failure).rstrip("\r\n"))
    if not _home.same_path(_home.resolve_directory(top), worktree):
        raise DispatchError(failure)
    shallow = _checked(worktree, "rev-parse", "--is-shallow-repository", failure=failure).strip()
    if shallow == "true" or _git(worktree, "config", "--get-regexp", r"^(extensions\.partialclone|remote\..*\.promisor)$").returncode == 0:
        raise DispatchError("contained dispatch needs a complete Git repository")
    if _git(worktree, "config", "--type=bool", "--get", "core.sparseCheckout").stdout.strip() == "true":
        raise DispatchError("contained dispatch needs a full Git checkout")
    head = _git(worktree, "symbolic-ref", "--quiet", "HEAD")
    commit = _checked(worktree, "rev-parse", "--verify", "HEAD^{commit}", failure=failure).strip()
    ref = head.stdout.strip() if head.returncode == 0 else None
    if review_commit is None:
        if ref is None or not ref.startswith("refs/heads/"):
            raise DispatchError("contained builds need an attached Git branch")
        if _git(worktree, "config", "--type=bool", "--get", "commit.gpgSign").stdout.strip() == "true":
            raise DispatchError("contained builds do not have the host's Git signing setup")
    elif head.returncode != 1 or commit != review_commit:
        raise DispatchError("contained reviews need a detached Git worktree at the requested commit")
    _check_files(worktree)
    if _checked(worktree, "status", "--porcelain=v1", "--untracked-files=all", failure=failure):
        raise DispatchError(failure)
    return Target(worktree, commit, ref)


def _init(folder: Path, target: Target) -> None:
    object_format = "sha256" if len(target.commit) == 64 else "sha1"
    folder.mkdir()
    _checked(folder, "init", "--quiet", "--template=", f"--object-format={object_format}", failure="could not initialize the contained exchange", isolated=True)
    _checked(
        folder,
        "fetch",
        "--no-tags",
        "--no-write-fetch-head",
        "--no-recurse-submodules",
        "--no-auto-maintenance",
        target.worktree.as_uri(),
        target.commit,
        failure="could not seed the contained exchange at the admitted commit",
        isolated=True,
    )


def staging(target: Target, root: Path) -> Exchange:
    root = _home.full_path(root)
    temp = target.worktree / ".legion" / "temp"
    if not _home.is_under(root, temp) or not _home.owner_path_safe(root, target.worktree):
        raise DispatchError("contained staging needs a fresh unlinked directory inside the worktree temp folder")
    try:
        root.mkdir(parents=True)
        exchange = Exchange(root)
        exchange.out.mkdir()
    except OSError as error:
        raise DispatchError("could not create the contained exchange in worktree temp") from error
    return exchange


def author(target: Target) -> tuple[str, str]:
    identity = _checked(target.worktree, "var", "GIT_AUTHOR_IDENT", failure="contained builds need a Git author name and email")
    name, address = identity.rsplit(" <", 1)
    return name, address.split(">", 1)[0]


def seed(target: Target, root: Path) -> Exchange:
    # Review binds the snapshot and out only. The root stays private.
    exchange = staging(target, root)
    try:
        _init(exchange.repo, target)
        if target.ref is None:
            checkout = ("--detach",)
        else:
            checkout = ("-c", RESULT_REF.removeprefix("refs/heads/"))
            # Copy only the author name and email from the host's Git configuration.
            for key, value in zip(("user.name", "user.email"), author(target), strict=True):
                _checked(exchange.repo, "config", key, value, failure="could not set the contained Git author identity", isolated=True)
        _checked(exchange.repo, "switch", "--quiet", *checkout, target.commit, failure="could not check out the admitted commit", isolated=True)
    except OSError as error:
        raise DispatchError("could not create the contained exchange in worktree temp") from error
    return exchange


def mirror_bundle(target: Target, path: Path, previous: str | None) -> bool:
    if previous == target.commit:
        return False
    assert target.ref is not None
    base = []
    if previous and _git(target.worktree, "merge-base", "--is-ancestor", previous, target.commit).returncode == 0:
        base = [f"^{previous}"]
    failure = "could not package the admitted Contained commit"
    _checked(target.worktree, "bundle", "create", str(path), target.ref, *base, failure=failure)
    advertised = _checked(target.worktree, "bundle", "list-heads", str(path), failure=failure).split()
    if advertised != [target.commit, target.ref]:
        raise DispatchError("the Contained branch moved while packaging the admitted commit")
    return True


def _copy_bundle(exchange: Exchange, destination: Path, *, allow_missing: bool) -> bool:
    source = exchange.out / RESULT_BUNDLE
    refusal = "contained result needs a bounded regular Git bundle"
    if not _home.owner_path_safe(source, exchange.root):
        raise DispatchError(_home.link_refusal(source))
    try:
        info = source.lstat()
    except FileNotFoundError:
        if allow_missing and exchange.out.is_dir():
            return False
        raise DispatchError(refusal) from None
    except OSError:
        raise DispatchError(refusal) from None
    try:
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 0 < info.st_size <= _MAX_BUNDLE_SIZE:
            raise DispatchError(refusal)
        with source.open("rb") as incoming, destination.open("xb") as bundle:
            opened = os.fstat(incoming.fileno())
            if not os.path.samestat(info, opened) or info.st_size != opened.st_size:
                raise DispatchError(refusal)
            remaining = info.st_size
            while remaining and (chunk := incoming.read(min(remaining, 1024 * 1024))):
                bundle.write(chunk)
                remaining -= len(chunk)
            if remaining or incoming.read(1):
                raise DispatchError(refusal)
    except OSError:
        raise DispatchError(refusal) from None
    return True


def _refuse_path(reason: str, name: str) -> NoReturn:
    print(f"{reason}: {name!r}", file=sys.stderr, flush=True)
    raise DispatchError(reason)


def _check_result_paths(target: Target, staging: Path, tip: str) -> list[Path]:
    diff = _checked(staging, "diff", "--raw", "--no-renames", "-z", target.commit, tip, failure="could not check contained result paths", isolated=True)
    fields = diff.split("\0")[:-1]
    added = []
    changed = []
    deleted = set()
    worktree = target.worktree
    for header, name in zip(fields[::2], fields[1::2], strict=True):
        _, mode, _, _, status = header.split()
        parts = name.split("/")
        if parts[0].rstrip(" .").casefold() == ".legion":
            _refuse_path("contained result changes a Legion path", name)
        if any(re.search(r"~\d", part) for part in parts):
            _refuse_path("contained result changes a path with a short name", name)
        if mode == "120000":
            _refuse_path("contained result adds or changes a symbolic link", name)
        if status == "D":
            deleted.add(worktree / name)
        else:
            changed.append(name)
        if status == "A":
            added.append(name)
    if changed:
        _check_filters(worktree, "\0".join([*changed, ""]))
    if added:
        ignored = _git(worktree, "check-ignore", "--no-index", "-z", "--stdin", input="\0".join([*added, ""]))
        if ignored.returncode == 0:
            _refuse_path("contained result adds a path ignored by the host worktree", ignored.stdout.split("\0", 1)[0])
        if ignored.returncode != 1:
            raise DispatchError("could not check contained result paths against host Git ignore rules")
    paths = []
    for name in added:
        path = worktree / name
        # Git can replace a deleted tracked file with a directory. Walk links up to that file.
        existing = next((parent for parent in path.parents if parent in deleted), path)
        if not _home.is_under(path, worktree) or not _home.owner_path_safe(existing, worktree) or (existing == path and path.exists()):
            _refuse_path("contained result would overwrite an existing checkout path", name)
        if any(parent.is_file() for parent in existing.parents if _home.is_under(parent, worktree)):
            _refuse_path("contained result needs a directory at an existing checkout file", name)
        paths.append(path)
    return paths


def _restore_checkout(target: Target, index: Path, original_index: bytes, added: list[Path], directories: dict[Path, bool]) -> None:
    failure = "contained checkout could not be restored after import failed"
    try:
        _checked(target.worktree, "read-tree", "--reset", "-u", target.commit, failure=failure)
        for path in added:
            if path.is_file():
                path.unlink()
        for folder in sorted(directories, key=lambda path: len(path.parts), reverse=True):
            if directories[folder]:
                folder.mkdir(parents=True, exist_ok=True)
            elif folder.is_dir():
                folder.rmdir()
        if index.read_bytes() != original_index:
            atomic_write_bytes(index, original_index)
    except OSError as error:
        raise DispatchError(f"{failure}: {error}") from None


def _advance(target: Target, ref: str, staging: Path, bundle: Path, tip: str) -> None:
    worktree = target.worktree
    failure = "Git could not advance the clean contained target"
    _checked(
        worktree,
        "fetch",
        "--no-tags",
        "--no-write-fetch-head",
        "--no-recurse-submodules",
        "--no-auto-maintenance",
        str(bundle),
        RESULT_REF,
        failure=failure,
        isolated=True,
    )
    command, env = _git_command(worktree, "-c", "core.filesRefLockTimeout=0", "-c", "core.packedRefsTimeout=0", "update-ref", "--stdin")
    try:
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, creationflags=hidden_creation_flags()) as transaction:
            assert transaction.stdin is not None
            assert transaction.stdout is not None
            # Prepare locks the branch and checks the expected old tip. EOF aborts an uncommitted transaction.
            transaction.stdin.write(f"start\nupdate {ref} {tip} {target.commit}\nprepare\n".encode("utf-8", errors="surrogateescape"))
            transaction.stdin.flush()
            if transaction.stdout.readline().strip() != b"start: ok" or transaction.stdout.readline().strip() != b"prepare: ok":
                raise DispatchError("contained target moved or its Git ref is locked")
            if capture(worktree) != target:
                raise DispatchError("contained target moved since admission")
            added = _check_result_paths(target, staging, tip)
            directories = {parent: parent.is_dir() for path in added for parent in path.parents if _home.is_under(parent, worktree)}
            index = Path(_checked(worktree, "rev-parse", "--path-format=absolute", "--git-path", "index", failure=failure).rstrip("\r\n"))
            original_index = index.read_bytes()
            try:
                _checked(worktree, "read-tree", "-m", "-u", target.commit, tip, failure=failure)
                transaction.stdin.write(b"commit\n")
                transaction.stdin.flush()
                if transaction.stdout.readline().strip() != b"commit: ok":
                    raise DispatchError(failure)
            except (DispatchError, OSError):
                current = _git(worktree, "rev-parse", "--verify", ref).stdout.strip()
                if current == tip:
                    return
                if current != target.commit:
                    raise DispatchError("could not confirm the contained target tip after the checkout write") from None
                _restore_checkout(target, index, original_index, added, directories)
                raise
    except OSError:
        raise DispatchError(failure) from None


def import_result(target: Target, exchange: Exchange, *, guest_tip: str | None = None) -> str | None:
    # The runner calls this after guest writers have stopped, under the repository guard.
    if target.ref is None:
        raise DispatchError("contained review snapshots do not accept Git results")
    bundle = exchange.root / RESULT_BUNDLE
    staging = exchange.root / "import"
    if not _copy_bundle(exchange, bundle, allow_missing=guest_tip == target.commit):
        return None
    try:
        _init(staging, target)
    except OSError as error:
        raise DispatchError("could not create private contained import staging") from error
    failure = "contained result bundle is invalid or incomplete"
    heads = _checked(staging, "bundle", "list-heads", str(bundle), failure=failure, isolated=True).split()
    if len(heads) != 2 or heads[1] != RESULT_REF:
        raise DispatchError(f"contained result bundle must advertise only {RESULT_REF}")
    _checked(staging, "bundle", "verify", str(bundle), failure=failure, isolated=True)
    _checked(staging, "fetch", "--no-tags", "--no-write-fetch-head", "--no-auto-maintenance", str(bundle), f"{RESULT_REF}:{RESULT_REF}", failure=failure, isolated=True)
    tip = _checked(staging, "rev-parse", "--verify", f"{RESULT_REF}^{{commit}}", failure=failure, isolated=True).strip()
    if tip != heads[0] or _git(staging, "merge-base", "--is-ancestor", target.commit, tip, isolated=True).returncode:
        raise DispatchError("contained result must descend from the admitted commit")
    _checked(staging, "fsck", "--strict", "--no-dangling", tip, failure=failure, isolated=True)
    _checked(staging, "read-tree", tip, failure=failure, isolated=True)
    _check_files(staging, isolated=True)
    if capture(target.worktree) != target:
        raise DispatchError("contained target moved since admission")
    if tip != target.commit:
        _advance(target, target.ref, staging, bundle, tip)
    return tip
