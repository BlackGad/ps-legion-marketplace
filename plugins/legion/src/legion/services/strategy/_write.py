# Changes goals, milestones, tasks and the backlog under .legion/state and commits each change in the Git repository
# that owns the state. The repository guard covers a whole write: reread, revision check, safety checks, write, commit.
# The steps: _places.py, _planned_change.py, _safe_files.py and _publishing.py.

from pathlib import Path
from typing import cast

from legion.core._launch_record import GuardianLaunch
from legion.core._strategy_models import BacklogList, GoalList
from legion.services.artifacts import _packs
from legion.services.stores import Stores
from legion.services.strategy import _activity, _history, _read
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
                    roadmap, backlog = _read.goals_list(root), _read.backlog_list(root)
                    outcome.result["next"] = _read.what_next(roadmap, backlog, outcome.finished)
                except Exception as error:
                    outcome.result["next"] = None
                    detail = str(error) if isinstance(error, _read.StrategyError) else type(error).__name__
                    outcome.result["nextProblem"] = f"Could not propose what comes next ({detail}). Read the goals and backlog again."
                else:
                    if outcome.filed is not None:
                        entry = _history.read(outcome.filed.name, change.writes[outcome.filed])
                        if entry and (unused := _unused_artifacts(root, roadmap, backlog, entry.artifact_ids, entry.file or "")) is not None:
                            outcome.result["unusedArtifacts"] = unused
        if change.companions:
            outcome.result["markdown"] = str(next(iter(change.companions)))
        return outcome.result


def _unused_artifacts(repo: Path, roadmap: GoalList, backlog: BacklogList, identifiers: list[str], filed: str) -> list[dict[str, object]] | None:
    if not identifiers:
        return []
    users = _read.project_artifact_users(repo, roadmap, backlog, excluding=filed)
    if users is None:
        return None
    candidates = [identifier for identifier in identifiers if identifier not in users]
    if not candidates:
        return []
    try:
        reading = _packs.project_packs(repo).list()
    except (OSError, ValueError):
        return None
    if reading["problems"]:
        return None
    titles = {pack["id"]: pack["title"] for pack in cast(list[dict[str, str]], reading["packs"])}
    return [{"id": identifier, "title": titles[identifier]} for identifier in candidates if identifier in titles]
