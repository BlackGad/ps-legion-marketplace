# Applies a planned change without losing anyone's work. Before it touches a file, it lists the files, refuses links,
# unsaved removals and stale read tags, and checks each file again right before its own change.

import os
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import IO, Optional

from legion.core._atomic_write import atomic_write_bytes
from legion.core._home import (
    is_reparse,
    tree_has_reparse,
)
from legion.core._run import run_command
from legion.services.strategy import _activity
from legion.services.strategy._places import files_under
from legion.services.strategy._publishing import GIT_SECONDS
from legion.services.strategy._read import StrategyError
from legion.services.strategy._write_models import Change, Files, Snapshot


class _ChangedError(Exception):
    def __init__(self, path: Path) -> None:
        super().__init__()
        self.path = path


def tag_refusal(conflicts: dict[str, str | None], missing: list[str] | None = None) -> StrategyError:
    oldest = min((tag for tag in conflicts.values() if tag is not None and _activity.TAG_PATTERN.fullmatch(tag)), default=None)
    lines = [f"{path} (you saw {tag if tag is not None else 'no tag'})" for path, tag in sorted(conflicts.items())]
    hint = f"read the log from {oldest}" if oldest else "read fresh"
    return StrategyError("\n".join(["changed since you read it:", *lines, hint, *(missing or [])]))


class SafeFiles:
    def __init__(self, state: Path, change: Change) -> None:
        self._state = state
        self._change = change
        self._hashes: dict[Path, Optional[str]] = {}
        self._done: list[Path] = []

    def take_snapshot(self) -> Snapshot:
        # Call right after planning, inside the guard: what is hashed here is what each later step must still find.
        files = self._change_files()
        self._refuse_links(files)
        checked = {self._state / name for name in files.rewritten | files.removed}
        if self._change.seen is not None:
            checked.update(self._change.folder_files)
        hashes = {path: _activity.file_digest(self._state, path) for path in checked}
        for name in sorted(files.created):
            if os.path.lexists(self._state / name):
                raise StrategyError(f"{name.as_posix()} already exists; read it first")
        if move := self._change.move:
            for path in self._change.writes:
                if path.is_relative_to(move.destination):
                    hashes[path] = hashes.get(move.source / path.relative_to(move.destination))
        return Snapshot(files, hashes)

    def check_tags(self, current: _activity.StrategySession, tags: dict[str, str], snapshot: Snapshot | None = None, *, require_all: bool = True) -> None:
        folder = self._change.seen
        if snapshot is None:
            assert folder is not None
            existing = {path.relative_to(self._state) for path in self._change.folder_files}
            orders = set()
        else:
            files = snapshot.files
            existing = {path for path in files.rewritten | files.removed if snapshot.hashes[self._state / path] is not None}
            orders = {path for path in files.created | files.rewritten if path.name == "order.json"}
            if folder is not None:
                existing = {path for path in existing if not (self._state / path).is_relative_to(folder)}
                orders = {path for path in orders if not (self._state / path).is_relative_to(folder)}
        guarded = {path for path in existing | orders if not path.is_relative_to("history")}
        current_tags = current.tags_for(path.as_posix() for path in guarded)
        roots = [folder] if snapshot is None and folder is not None else self._change.trees
        conflicts: dict[str, str | None] = {}
        missing: list[str] = []
        for path in sorted(guarded):
            name = path.as_posix()
            seen = tags.get(name)
            if seen is None:
                if not require_all:
                    continue
                absolute = self._state / path
                if any(root != absolute and absolute.is_relative_to(root) for root in roots):
                    conflicts[name] = None
                else:
                    missing.append(f"read {name} first")
            elif path in existing:
                if seen == "none" or seen != current_tags[name]:
                    conflicts[name] = seen
            elif seen != "none":
                conflicts[name] = seen
        if snapshot is None:
            prefix = roots[0].relative_to(self._state).as_posix() + "/"
            conflicts.update({name: tag for name, tag in tags.items() if name.startswith(prefix) and tag != "none" and name not in current_tags})
        if conflicts:
            raise tag_refusal(conflicts, missing)
        if missing:
            raise StrategyError("\n".join(missing))

    def check_saved(self, files: Files) -> None:
        # A file Legion deletes must match its blob in the last commit, so Git can bring it back.
        # The folders go to Git, and the file names go through its input, so a large folder fits any command line.
        roots = sorted(self._name(tree) for tree in self._change.trees)
        if not roots:
            return
        tracked: dict[str, str] = {}
        for entry in self._git(["ls-tree", "-r", "-z", "HEAD", "--", *roots]).split("\0"):
            if entry:
                meta, _, name = entry.partition("\t")
                tracked[name] = meta.split()[2]
        names = sorted(path.as_posix() for path in files.removed)
        # The file list goes to Git one name per line. Legion never creates a name with a line break.
        if any("\n" in name or "\r" in name for name in names):
            raise StrategyError("a file name under the state folder contains a line break; rename it first")
        for name in sorted(set(names) ^ set(tracked)):
            raise StrategyError(f"commit or restore {name} first")
        staged = self._git(["diff", "--cached", "--relative", "--name-only", "-z", "--", *roots]).split("\0")
        for name in staged:
            if name:
                raise StrategyError(f"commit or unstage {name} first")
        with tempfile.TemporaryFile() as listing:
            # Git reads these names from the repository root, so they are absolute.
            listing.write("\n".join(str(self._state / name) for name in names).encode("utf-8"))
            listing.seek(0)
            blobs = self._git(["hash-object", "--stdin-paths"], listing).splitlines()
        if len(blobs) != len(names):
            raise StrategyError("strategy files could not be checked in Git; retry after checking Git")
        for name, blob in zip(names, blobs, strict=True):
            if tracked[name] != blob:
                raise StrategyError(f"commit or restore {name} first")

    def apply(self, snapshot: Snapshot) -> None:
        # Each file is checked again right before its own change. A mismatch stops the write and leaves what is done in place.
        self._hashes = snapshot.hashes
        self._done = []
        try:
            if move := self._change.move:
                self._check_tree(move.source)
                if os.path.lexists(move.destination):
                    raise _ChangedError(move.destination)
                move.destination.parent.mkdir(parents=True, exist_ok=True)
                move.source.rename(move.destination)
                self._done.append(move.destination)
            for path, data in self._change.companions.items():
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("xb") as file:
                    file.write(data)
                self._done.append(path)
            for path, data in self._change.writes.items():
                atomic_write_bytes(path, data, verify=self._verifier(path))
                self._done.append(path)
            for path in self._change.removes:
                self._remove_path(path)
        except (_ChangedError, OSError) as error:
            raise StrategyError(self._stopped_message(error)) from None

    def _stopped_message(self, error: _ChangedError | OSError) -> str:
        message = f"strategy change could not be written: {error}"
        if isinstance(error, _ChangedError):
            message = f"changed while Legion was writing: {self._name(error.path)}; nothing was committed"
        if self._done:
            message += f"; already written: {', '.join(self._name(path) for path in self._done)}"
        if (move := self._change.move) and move.destination in self._done:
            source, destination = self._name(move.source), self._name(move.destination)
            message += f"; the move from {source} to {destination} stopped half way. Keep your edits, reconcile the move against the state Git history, then retry"
        return message

    def _name(self, path: Path) -> str:
        return path.relative_to(self._state).as_posix()

    def _walk(self, folder: Path) -> list[Path]:
        return files_under(self._state, folder)

    def _change_files(self) -> Files:
        destination = self._change.move.destination if self._change.move else None
        created = {*self._change.companions, *self._change.created, *([destination] if destination else [])}
        # Files under a move destination are checked against their source file.
        rewritten = {path for path in self._change.writes if path not in created and not (destination and path.is_relative_to(destination))}
        removed: set[Path] = set()
        for tree in self._change.trees:
            # An absent file has nothing to delete; `check_saved` still asks Git about its name.
            if tree.is_dir():
                removed.update(self._change.folder_files or self._walk(tree))
            elif os.path.lexists(tree):
                removed.add(tree)
        return Files(*({path.relative_to(self._state) for path in paths} for paths in (created, rewritten, removed)))

    def _refuse_links(self, files: Files) -> None:
        trees = self._change.trees
        for path in [*(self._state / name for names in (files.created, files.rewritten, files.removed) for name in names), *trees]:
            for current in (path, *path.parents):
                if is_reparse(current):
                    raise StrategyError("links are not followed")
                if current == self._state:
                    break
        if any(tree.is_dir() and tree_has_reparse(tree) for tree in trees):
            raise StrategyError("links are not followed")

    def _git(self, arguments: list[str], stdin: Optional[IO[bytes]] = None) -> str:
        try:
            result = run_command("git", ["--literal-pathspecs", "-C", str(self._state), *arguments], timeout=GIT_SECONDS, stdin=stdin)
        except OSError:
            raise StrategyError("strategy files could not be checked in Git; retry after checking Git") from None
        if result.exit_code:
            raise StrategyError("strategy files could not be checked in Git; retry after checking Git")
        return result.output

    def _digest_matches(self, path: Path) -> bool:
        return _activity.file_digest(self._state, path) == self._hashes.get(path)

    def _verifier(self, path: Path) -> Callable[[], bool]:
        def check() -> bool:
            if not self._digest_matches(path):
                raise _ChangedError(path)
            return True

        return check

    def _check_tree(self, tree: Path) -> None:
        if tree_has_reparse(tree):
            raise _ChangedError(tree)
        expected = {path: digest for path, digest in self._hashes.items() if path.is_relative_to(tree)}
        found = {path: _activity.file_digest(self._state, path) for path in self._walk(tree)}
        if found != expected:
            raise _ChangedError(min(path for path, _ in set(found.items()) ^ set(expected.items())))

    def _remove_tree(self, tree: Path) -> None:
        # Only verified files are deleted, one by one. A folder that still holds anything else stays, with that file.
        self._check_tree(tree)
        # The item's own record goes first, so a half removed folder never passes for the whole item.
        for path in sorted(self._walk(tree), key=lambda path: (len(path.parts), path.suffix != ".json", path)):
            self._remove_path(path)
        for root, _, _ in os.walk(tree, topdown=False):
            try:
                Path(root).rmdir()
            except OSError:
                raise _ChangedError(next(Path(root).iterdir(), Path(root))) from None

    def _remove_path(self, path: Path) -> None:
        if path.is_dir():
            self._remove_tree(path)
            return
        if not self._digest_matches(path):
            raise _ChangedError(path)
        if os.path.lexists(path):
            path.unlink(missing_ok=True)
            self._done.append(path)
