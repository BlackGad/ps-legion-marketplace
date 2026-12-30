import re
from pathlib import Path

from legion.core._home import owner_path_safe
from legion.core._strategy_models import (
    BacklogItem,
    Goal,
    GoalList,
    Milestone,
    Task,
)
from legion.services.strategy._places import Places
from legion.services.strategy._read import StrategyError, state_folder

_QUOTE = r"(?m)^>(?: |(?=\r?$))"


def _companion(repo: Path, kind: str, identifier: str, goal: str | None = None, milestone: str | None = None) -> str:
    places = Places(state_folder(repo))
    place = places.place(kind, identifier, goal, milestone)
    if not owner_path_safe(place.companion, repo):
        raise StrategyError("links are not followed")
    data = places.companion(place)
    return data.decode("utf-8") if data else ""


def backlog_words(repo: Path, item: BacklogItem) -> dict[str, str]:
    try:
        text = _companion(repo, "backlog", item.id).replace("\r\n", "\n").strip()
    except (StrategyError, OSError):
        return {"error": "Notes could not be read."}
    # Backlog add writes the owner's intent as an opening quote, then copies the reason.
    quote = re.match(r"(?:>(?: [^\n]*|(?=\n|$))(?:\n|$))+", text)
    rest = text[quote.end() :].strip() if quote else text
    words = {"label": "Your words", "text": re.sub(_QUOTE, "", quote[0]).strip()} if quote else {}
    if rest and (not quote or rest != item.reason.strip()):
        words["notes"] = rest
    return words


def work_key(item: Goal | Milestone | Task) -> str:
    if isinstance(item, Task):
        return f"task:{item.goal_id}/{item.milestone_id}/{item.id}"
    if isinstance(item, Milestone):
        return f"milestone:{item.goal_id}/{item.id}"
    return f"goal:{item.id}"


def opened_words(repo: Path, roadmap: GoalList, key: str) -> dict[str, str]:
    goals = [goal for goal in roadmap.goals if goal.status not in ("done", "dropped")]
    milestones = [*roadmap.milestones, *(milestone for goal in goals for milestone in goal.milestones or [])]
    milestones = [milestone for milestone in milestones if milestone.status != "dropped"]
    tasks = [*roadmap.tasks, *(task for milestone in milestones for task in milestone.tasks or [])]
    item = next((item for item in [*goals, *milestones, *tasks] if work_key(item) == key), None)
    if item is None:
        return {}
    kind = key.partition(":")[0]
    goal = item.goal_id if isinstance(item, (Milestone, Task)) else None
    milestone = item.milestone_id if isinstance(item, Task) else None
    try:
        text = _companion(repo, kind, item.id, goal, milestone)
    except (StrategyError, OSError):
        return {"id": key, "error": "Your words could not be read."}
    # A note keeps the words behind `>` marks. The page already says whose words they are.
    return {"id": key, "text": re.sub(_QUOTE, "", text)} if text else {}
