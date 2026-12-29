# Commits the files of one applied change in the Git repository that owns the state. A failed commit leaves the
# written files in place, and Git holds the last good state.

import tempfile
from pathlib import Path

from legion.core._run import run_command
from legion.services.strategy import _activity
from legion.services.strategy._read import StrategyError
from legion.services.strategy._write_models import Change, Snapshot

GIT_SECONDS = 20


def _planned_files(state: Path, change: Change, snapshot: Snapshot) -> list[str]:
    # Every file the change writes, creates, deletes or moves: never a folder, so a file saved meanwhile is not collected.
    paths = {*change.writes, *change.companions, *(state / name for name in snapshot.files.removed)}
    if move := change.move:
        paths.update(move.destination / path.relative_to(move.source) for path in list(paths) if path.is_relative_to(move.source))
    return sorted(path.relative_to(state).as_posix() for path in paths)


def publish(state: Path, change: Change, snapshot: Snapshot, subject: str, why: str, tag: str) -> None:
    message = ["-m", subject, *(["-m", why] if why else []), "-m", f"{_activity.TRAILER}: {tag}"]
    names = _planned_files(state, change, snapshot)
    # Git reads the file names from its input, one per line, so a large folder fits any command line.
    for arguments in (["add", "-A"], ["commit", "--quiet", *message]):
        with tempfile.TemporaryFile() as listing:
            listing.write("\n".join(names).encode("utf-8"))
            listing.seek(0)
            result = run_command("git", ["--literal-pathspecs", "-C", str(state), *arguments, "--pathspec-from-file=-"], timeout=GIT_SECONDS, stdin=listing)
        if result.exit_code:
            raise StrategyError("strategy change could not be committed; check Git, then follow Stopped write in the legion-overseer read-tools reference before any retry")
