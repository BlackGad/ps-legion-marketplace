# Changes goals, milestones, tasks and the backlog under .legion/state and commits each change in the Git repository
# that owns the state. The repository guard covers a whole write: reread, revision check, safety checks, write, commit.
# The steps: _places.py, _planned_change.py, _safe_files.py and _publishing.py.

from pathlib import Path
from typing import cast

from legion.core._launch_record import GuardianLaunch
from legion.services.stores import Stores
from legion.services.strategy import _activity, _read
from legion.services.strategy._places import Places
from legion.services.strategy._planned_change import ChangePlanner, RevisionChangedError
from legion.services.strategy._publishing import publish
from legion.services.strategy._safe_files import SafeFiles, tag_refusal
from legion.services.strategy._write_inputs import Group, validate_write


def write_request(group: Group, arguments: dict[str, object], stores: Stores, caller: GuardianLaunch | None) -> dict[str, object]:
    item = validate_write(group, arguments)
    action = cast(str, arguments["action"])
    tags = cast(dict[str, str], arguments["tags"])
    repo = Path(path) if (path := cast(str | None, arguments.get("repo"))) is not None else Path.cwd()
    why, intent = cast(str | None, arguments.get("why")), cast(str | None, arguments.get("intent"))
    with _activity.session(repo, stores, operation="write", caller=caller) as current:
        state = current.state
        try:
            outcome = ChangePlanner(Places(state, current.last_commit), current.tags_for, tags).plan(group, action, item, why, intent)
        except RevisionChangedError as error:
            seen = tags.get(error.file)
            if seen and _activity.TAG_PATTERN.fullmatch(seen) and seen != current.tags_for([error.file])[error.file]:
                raise tag_refusal({error.file: seen}) from None
            raise
        change = outcome.change
        if outcome.subject:
            files = SafeFiles(state, change)
            snapshot = files.take_snapshot()
            files.check_tags(current, snapshot, tags)
            files.check_saved(snapshot.files)
            pending = current.begin_write(outcome.subject, change, snapshot)
            files.apply(snapshot)
            publish(state, change, snapshot, outcome.subject, outcome.why, pending.tag)
            current.record_write(pending.hashes)
            outcome.result["tags"] = dict.fromkeys(pending.hashes, pending.tag)
            if outcome.finished is not None:
                root = state.parents[1]
                try:
                    outcome.result["next"] = _read.what_next(_read.goals_list(root), _read.backlog_list(root), outcome.finished)
                except Exception as error:
                    outcome.result["next"] = None
                    detail = str(error) if isinstance(error, _read.StrategyError) else type(error).__name__
                    outcome.result["nextProblem"] = f"Could not propose what comes next ({detail}). Read the goals and backlog again."
        if change.companions:
            outcome.result["markdown"] = str(next(iter(change.companions)))
        return outcome.result
