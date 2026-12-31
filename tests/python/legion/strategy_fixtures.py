import json
import shutil
import subprocess
from pathlib import Path
from typing import Any, Optional

import pytest
from legion.core._home import legion_home, selected_home
from legion.core._launch_record import GuardianLaunch
from legion.services.stores import Stores
from legion.services.strategy import backlog_list
from legion.services.strategy._write import write_request
from legion.services.strategy._write_inputs import Group, Target

GOAL = "20261101-100000-a001"
SIDE = "20261101-100100-a002"
DOCS = "20261101-100200-b001"
REVIEW = "20261101-100300-b002"
POLISH = "20261101-100400-b003"
OTHER = "20261101-100500-b004"
ITEM_ONE = "20261102-090000-c001"
ITEM_TWO = "20261102-090100-c002"
ITEM_THREE = "20261103-090200-c003"
CLOSED_GOAL = "20261001-100000-d001"
SMALL_GOAL = "20000101-000000-0000"
SMALL_MILESTONE = "20000101-000001-0000"
SMALL_FOLDER = f"goals/{SMALL_GOAL}/milestones/{SMALL_MILESTONE}"
SMALL_COUNTER = f"{SMALL_FOLDER}/milestone.json"
SMALL_ORDER = f"{SMALL_FOLDER}/tasks/order.json"


def seed_small_request(repo: Path, *, status: str = "active") -> Path:
    state = repo / ".legion/state"
    write_json(state / f"goals/{SMALL_GOAL}/goal.json", item(SMALL_GOAL, "On its own", "planned"))
    folder = state / SMALL_FOLDER
    write_json(folder / "milestone.json", item(SMALL_MILESTONE, "Small requests", "planned", goalId=SMALL_GOAL, lastNumber=7))
    write_tasks(folder, SMALL_GOAL, SMALL_MILESTONE, [("7", "Fix the links", status, None)])
    return state


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def write_scaffold(repo: Path) -> None:
    legion = repo / ".legion"
    write_json(legion / "configuration/project.json", {})
    (legion / "configuration/workflow.md").write_text("# Workflow\n", encoding="utf-8")
    (legion / "scripts").mkdir()
    (legion / "scripts/index.md").write_text("# Scripts\n", encoding="utf-8")


def write_orchestrated_scaffold(repo: Path) -> None:
    # The files a repository needs to count as orchestrated; the caller tracks them in Git.
    write_scaffold(repo)
    write_json(repo / ".legion/configuration/project.json", {"schemaVersion": 1})


def track_scaffold(repo: Path) -> None:
    write_orchestrated_scaffold(repo)
    (repo / ".legion/state").mkdir()
    git = shutil.which("git")
    assert git is not None
    subprocess.run([git, "-C", str(repo), "init", "--quiet"], check=True)
    subprocess.run([git, "-C", str(repo), "add", ".legion/configuration", ".legion/scripts"], check=True)
    subprocess.run([git, "-C", str(repo), "-c", "user.name=Fixture Owner", "-c", "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "Fixture"], check=True)
    backlog_list(repo)


def item(identifier: str, title: str, status: str, **more: Any) -> dict[str, Any]:
    return {"id": identifier, "title": title, "status": status, "revision": 1, **more}


def write_tasks(milestone_dir: Path, goal: str, milestone: str, tasks: list[tuple[str, str, str, Optional[str]]]) -> None:
    for number, title, status, waiting in tasks:
        extra = {"waitingOn": waiting} if waiting else {}
        write_json(milestone_dir / f"tasks/{number}.json", item(number, title, status, goalId=goal, milestoneId=milestone, **extra))
    write_json(milestone_dir / "tasks/order.json", [number for number, *_ in tasks])


# Goal "Build docs" is current: milestone "Publish guide" runs tasks 2 and 2.1 in parallel, task 3 waits for CI.
# "Review" is ordered after it, "Polish" is not ordered. "Side work" is undecided and carries a tracker marker.
def seed(repo: Path) -> Path:
    state = repo / ".legion/state"
    goals = state / "goals"
    write_json(goals / "order.json", [GOAL])
    write_json(goals / GOAL / "goal.json", item(GOAL, "Build docs", "active"))
    write_json(goals / SIDE / "goal.json", item(SIDE, "Side work", "planned", external={"provider": "github", "id": "142"}))
    milestones = goals / GOAL / "milestones"
    write_json(milestones / "order.json", [DOCS, REVIEW])
    write_json(milestones / DOCS / "milestone.json", item(DOCS, "Publish guide", "active", goalId=GOAL))
    write_json(milestones / REVIEW / "milestone.json", item(REVIEW, "Review", "planned", goalId=GOAL))
    write_json(milestones / POLISH / "milestone.json", item(POLISH, "Polish", "planned", goalId=GOAL))
    write_tasks(milestones / DOCS, GOAL, DOCS, [("1", "Write intro", "done", None), ("2", "Edit", "active", None), ("2.1", "Fix links", "active", None), ("3", "Ship", "waiting", "CI")])
    write_tasks(milestones / REVIEW, GOAL, REVIEW, [("1", "Read it", "planned", None)])
    write_json(goals / SIDE / "milestones" / OTHER / "milestone.json", item(OTHER, "Chores", "planned", goalId=SIDE))
    backlog = state / "backlog"
    write_json(backlog / "order.json", [ITEM_TWO])
    write_json(backlog / f"{ITEM_ONE}.json", item(ITEM_ONE, "Slugify registry", "open", origin="Build docs", reason="too big"))
    write_json(backlog / f"{ITEM_TWO}.json", item(ITEM_TWO, "Dark mode", "planned", origin="owner", reason="asked"))
    return state


def history(state: Path) -> None:
    folder = state / "history"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "backlog-2026.md").write_text(
        f"| id | title | date | outcome | why |\n| --- | --- | --- | --- | --- |\n| {ITEM_THREE} | Old \\| idea | 2026-11-04 | removed | not needed |\n| broken row |\n",
        encoding="utf-8",
    )
    (folder / "goals-2026.md").write_text(
        "| id | kind | title | parent | date | outcome | why | link |\n| --- | --- | --- | --- | --- | --- | --- | --- |\n"
        f"| {CLOSED_GOAL} | goal | Shipped goal | - | 2026-11-01 | done | finished | goals-2026/d001.md |\n",
        encoding="utf-8",
    )


@pytest.fixture
def paging_repo(shared_repo: Path) -> Path:
    backlog_list(shared_repo)
    backlog = shared_repo / f".legion/state/backlog/{ITEM_ONE}.json"
    entry = json.loads(backlog.read_bytes())
    entry["reason"] = "Café — parked detail.\n" * 2_000
    write_json(backlog, entry)
    return shared_repo


def write_strategy(
    repo: Path,
    group: Group,
    action: str,
    item: Optional[dict[str, object]] = None,
    why: Optional[str] = None,
    target: Optional[Target] = None,
    *,
    intent: Optional[str] = None,
    tags: dict[str, str],
    home: Optional[Path] = None,
    caller: Optional[GuardianLaunch],
) -> dict[str, Any]:
    # One write as the MCP tool sends it.
    scope = target.model_dump(by_alias=True, exclude_unset=True) if target else None
    sent = {"repo": str(repo), "action": action, "item": item, "why": why, "target": scope, "intent": intent, "tags": tags}
    owner_home = legion_home(selected_home(home))
    return write_request(group, {name: value for name, value in sent.items() if value is not None}, Stores(owner_home), caller)
