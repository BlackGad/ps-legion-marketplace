# Changes goals, milestones, tasks and the backlog under .legion/state and commits each change in the Git repository
# that owns the state. The repository guard covers a whole write: reread, revision check, safety checks, write, commit.
# The steps: _places.py, _planned_change.py, _safe_files.py and _publishing.py.

from pathlib import Path
from typing import cast

from legion.core._launch_record import GuardianLaunch
from legion.services.stores import Stores
from legion.services.strategy import _activity
from legion.services.strategy._places import text_value
from legion.services.strategy._planned_change import RevisionChangedError, plan_change
from legion.services.strategy._publishing import publish
from legion.services.strategy._safe_files import apply_change, check_saved, check_tags, tag_refusal, take_snapshot
from legion.services.strategy._write_inputs import Group, validate_write


def write_request(group: Group, arguments: dict[str, object], stores: Stores, caller: GuardianLaunch | None) -> dict[str, object]:
    kind, raw, target = validate_write(group, arguments)
    action = cast(str, arguments["action"])
    tags = cast(dict[str, str], arguments["tags"])
    repo = Path(path) if (path := text_value(arguments.get("repo"))) is not None else Path.cwd()
    why, intent = text_value(arguments.get("why")), text_value(arguments.get("intent"))
    with _activity.session(repo, stores, operation="write", caller=caller) as current:
        state = current.state
        try:
            outcome = plan_change(state, group, action, kind, raw, target, why, intent)
        except RevisionChangedError as error:
            seen = tags.get(error.file)
            if seen and _activity.TAG_PATTERN.fullmatch(seen) and seen != current.tags_for([error.file])[error.file]:
                raise tag_refusal({error.file: seen}) from None
            raise
        change = outcome.change
        if outcome.subject:
            snapshot = take_snapshot(state, change)
            check_tags(current, snapshot, change, tags)
            check_saved(state, change, snapshot.files)
            tag, hashes = current.begin_write(outcome.subject, change, snapshot)
            apply_change(change, snapshot)
            publish(state, change, snapshot, outcome.subject, outcome.why, tag)
            current.record_write(hashes)
            outcome.result["tags"] = dict.fromkeys(hashes, tag)
        if change.companions:
            outcome.result["markdown"] = str(next(iter(change.companions)))
        return outcome.result
