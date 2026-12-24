# Applies a planned change without losing anyone's work. Before it touches a file, it lists the files, refuses links,
# unsaved removals and stale read tags, and checks each file again right before its own change.

import os
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import IO, Optional

from legion.core._atomic_write import atomic_write_bytes
from legion.core._home import is_reparse, tree_has_reparse
from legion.core._run import run_command
from legion.services.strategy import _activity
from legion.services.strategy._publishing import GIT_SECONDS
from legion.services.strategy._read import StrategyError
from legion.services.strategy._write_models import Change, Files, Snapshot


class _ChangedError(Exception):
    def __init__(self, path: Path) -> None:
        super().__init__()
        self.path = path


def _name(state: Path, path: Path) -> str:
    return path.relative_to(state).as_posix()


def _walk(state: Path, folder: Path) -> list[Path]:
    def on_error(error: OSError) -> None:
        raise StrategyError(f"could not read {_name(state, Path(error.filename) if error.filename else folder)}")

    return [Path(root) / name for root, _, names in os.walk(folder, followlinks=False, onerror=on_error) for name in names]


def _trees(change: Change) -> list[Path]:
    return [*change.removes, *([change.move[0]] if change.move else [])]


def change_files(state: Path, change: Change) -> Files:
    destination = change.move[1] if change.move else None
    created = {*change.companions, *change.created, *([destination] if destination else [])}
    # Files under a move destination are checked against their source file.
    rewritten = {path for path in change.writes if path not in created and not (destination and path.is_relative_to(destination))}
    removed: set[Path] = set()
    for tree in _trees(change):
        removed.update(_walk(state, tree) if tree.is_dir() else [tree])
    return Files(*({path.relative_to(state) for path in paths} for paths in (created, rewritten, removed)))


def _refuse_links(state: Path, change: Change, files: Files) -> None:
    trees = _trees(change)
    for path in [*(state / name for names in (files.created, files.rewritten, files.removed) for name in names), *trees]:
        for current in (path, *path.parents):
            if is_reparse(current):
                raise StrategyError("links are not followed")
            if current == state:
                break
    if any(tree.is_dir() and tree_has_reparse(tree) for tree in trees):
        raise StrategyError("links are not followed")


def take_snapshot(state: Path, change: Change) -> Snapshot:
    # Call right after planning, inside the guard: what is hashed here is what each later step must still find.
    files = change_files(state, change)
    _refuse_links(state, change, files)
    hashes = {state / name: _activity.file_digest(state, state / name) for name in files.rewritten | files.removed}
    for name in sorted(files.created):
        if os.path.lexists(state / name):
            raise StrategyError(f"{name.as_posix()} already exists; read it first")
    if change.move:
        source, destination = change.move
        for path in change.writes:
            if path.is_relative_to(destination):
                hashes[path] = hashes.get(source / path.relative_to(destination))
    return Snapshot(state, files, hashes)


def _git(state: Path, arguments: list[str], stdin: Optional[IO[bytes]] = None) -> str:
    try:
        result = run_command("git", ["--literal-pathspecs", "-C", str(state), *arguments], timeout=GIT_SECONDS, stdin=stdin)
    except OSError:
        raise StrategyError("strategy files could not be checked in Git; retry after checking Git") from None
    if result.exit_code:
        raise StrategyError("strategy files could not be checked in Git; retry after checking Git")
    return result.output


def check_saved(state: Path, change: Change, files: Files) -> None:
    # A file Legion deletes must match its blob in the last commit, so Git can bring it back.
    # The folders go to Git, and the file names go through its input, so a large folder fits any command line.
    roots = sorted(_name(state, tree) for tree in _trees(change))
    if not roots:
        return
    tracked: dict[str, str] = {}
    for entry in _git(state, ["ls-tree", "-r", "-z", "HEAD", "--", *roots]).split("\0"):
        if entry:
            meta, _, name = entry.partition("\t")
            tracked[name] = meta.split()[2]
    names = sorted(path.as_posix() for path in files.removed)
    # The file list goes to Git one name per line. Legion never creates a name with a line break.
    if any("\n" in name or "\r" in name for name in names):
        raise StrategyError("a file name under the state folder contains a line break; rename it first")
    for name in sorted(set(names) ^ set(tracked)):
        raise StrategyError(f"commit or restore {name} first")
    staged = _git(state, ["diff", "--cached", "--relative", "--name-only", "-z", "--", *roots]).split("\0")
    for name in staged:
        if name:
            raise StrategyError(f"commit or unstage {name} first")
    with tempfile.TemporaryFile() as listing:
        # Git reads these names from the repository root, so they are absolute.
        listing.write("\n".join(str(state / name) for name in names).encode("utf-8"))
        listing.seek(0)
        blobs = _git(state, ["hash-object", "--stdin-paths"], listing).splitlines()
    if len(blobs) != len(names):
        raise StrategyError("strategy files could not be checked in Git; retry after checking Git")
    for name, blob in zip(names, blobs, strict=True):
        if tracked[name] != blob:
            raise StrategyError(f"commit or restore {name} first")


def _verifier(snapshot: Snapshot, path: Path) -> Callable[[], bool]:
    def check() -> bool:
        if _activity.file_digest(snapshot.state, path) != snapshot.hashes.get(path):
            raise _ChangedError(path)
        return True

    return check


def _check_tree(snapshot: Snapshot, tree: Path) -> None:
    if tree_has_reparse(tree):
        raise _ChangedError(tree)
    expected = {path: digest for path, digest in snapshot.hashes.items() if path.is_relative_to(tree)}
    found = {path: _activity.file_digest(snapshot.state, path) for path in _walk(snapshot.state, tree)}
    if found != expected:
        raise _ChangedError(min(path for path, _ in set(found.items()) ^ set(expected.items())))


def _remove_tree(snapshot: Snapshot, tree: Path, done: list[Path]) -> None:
    # Only verified files are deleted, one by one. A folder that still holds anything else stays, with that file.
    _check_tree(snapshot, tree)
    for path in _walk(snapshot.state, tree):
        _remove_path(snapshot, path, done)
    for root, _, _ in os.walk(tree, topdown=False):
        try:
            Path(root).rmdir()
        except OSError:
            raise _ChangedError(next(Path(root).iterdir(), Path(root))) from None


def _remove_path(snapshot: Snapshot, path: Path, done: list[Path]) -> None:
    if path.is_dir():
        _remove_tree(snapshot, path, done)
        return
    if _activity.file_digest(snapshot.state, path) != snapshot.hashes.get(path):
        raise _ChangedError(path)
    path.unlink(missing_ok=True)
    done.append(path)


def apply_change(change: Change, snapshot: Snapshot) -> None:
    # Each file is checked again right before its own change. A mismatch stops the write and leaves what is done in place.
    done: list[Path] = []
    try:
        if change.move is not None:
            source, destination = change.move
            _check_tree(snapshot, source)
            if os.path.lexists(destination):
                raise _ChangedError(destination)
            destination.parent.mkdir(parents=True, exist_ok=True)
            source.rename(destination)
            done.append(destination)
        for path, data in change.companions.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as file:
                file.write(data)
            done.append(path)
        for path, data in change.writes.items():
            atomic_write_bytes(path, data, verify=_verifier(snapshot, path))
            done.append(path)
        for path in change.removes:
            _remove_path(snapshot, path, done)
    except (_ChangedError, OSError) as error:
        if isinstance(error, _ChangedError):
            message = f"changed while Legion was writing: {_name(snapshot.state, error.path)}; nothing was committed"
        else:
            message = f"strategy change could not be written: {error}"
        if done:
            message += f"; already written: {', '.join(_name(snapshot.state, path) for path in done)}"
        if change.move is not None and change.move[1] in done:
            source, destination = (_name(snapshot.state, path) for path in change.move)
            message += f"; the move from {source} to {destination} stopped half way. Keep your edits, reconcile the move against the state Git history, then retry"
        raise StrategyError(message) from None


def tag_refusal(conflicts: dict[str, str | None], missing: list[str] | None = None) -> StrategyError:
    oldest = min((tag for tag in conflicts.values() if tag is not None and _activity.TAG_PATTERN.fullmatch(tag)), default=None)
    lines = [f"{path} (you saw {tag if tag is not None else 'no tag'})" for path, tag in sorted(conflicts.items())]
    hint = f"read the log from {oldest}" if oldest else "read fresh"
    return StrategyError("\n".join(["changed since you read it:", *lines, hint, *(missing or [])]))


def check_tags(current: _activity.StrategySession, snapshot: Snapshot, change: Change, tags: dict[str, str]) -> None:
    files = snapshot.files
    existing = {path for path in files.rewritten | files.removed if snapshot.hashes[current.state / path] is not None}
    orders = {path for path in files.created | files.rewritten if path.name == "order.json"}
    guarded = {path for path in existing | orders if not path.is_relative_to("history")}
    current_tags = current.tags_for(path.as_posix() for path in guarded)
    roots = _trees(change)
    conflicts: dict[str, str | None] = {}
    missing: list[str] = []
    for path in sorted(guarded):
        name = path.as_posix()
        seen = tags.get(name)
        if seen is None:
            absolute = current.state / path
            if any(root != absolute and absolute.is_relative_to(root) for root in roots):
                conflicts[name] = None
            else:
                missing.append(f"read {name} first")
        elif path in existing:
            if seen == "none" or seen != current_tags[name]:
                conflicts[name] = seen
        elif seen != "none":
            conflicts[name] = seen
    if conflicts:
        raise tag_refusal(conflicts, missing)
    if missing:
        raise StrategyError("\n".join(missing))
