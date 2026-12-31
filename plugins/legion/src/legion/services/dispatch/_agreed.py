# The artifacts that a run's task, its milestone and its goal hold, for the member's inbox.

from collections.abc import Sequence
from pathlib import Path

from legion.services.strategy import StrategyError, goals_list, goals_show

# Each artifact with its files; None files mean that it is gone or damaged.
Agreed = Sequence[tuple[str, list[Path] | None]]


def find(repo: Path | None, task_key: str | None) -> Agreed | None:
    # None means that the roadmap could not be read.
    if repo is None or task_key is None:
        return []
    try:
        try:
            shown = goals_show(repo, task_key).artifacts or []
        except StrategyError:
            # A key that a whole roadmap does not hold is an ordinary run. A damaged one may hide the task.
            if goals_list(repo).problems:
                raise
            return []
    except (StrategyError, OSError, ValueError):
        return None
    return list({entry.id: None if entry.missing else [Path(str(entry.folder), name) for name in entry.files or []] for entry in shown}.items())
