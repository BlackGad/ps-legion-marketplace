# The turn-end hook checks for pending runs, unsaved news of finished work and context rereads.
# Anything unclear, late or marked for shutdown allows the turn to end.

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING

from legion.core._home import (
    find_repo_root,
    owner_path_safe,
    resolve_directory,
    same_path,
    settings_path,
)
from legion.core._launch_record import (
    LAUNCH_ID,
    GuardianLaunch,
    hook_rule,
    is_member,
    read_guardian_launch,
)

if TYPE_CHECKING:
    from legion.core._place import Place
    from legion.services.sessions._session_store import SessionStore
    from legion.services.stores import Stores

BUDGET_SECONDS = 3.0


def turn_end(text: str, home: Path, environment: Mapping[str, str]) -> str:
    try:
        home = resolve_directory(home)
        event = json.loads(text)
        if not isinstance(event, dict) or is_member(environment):
            return "{}"
        if event.get("agent_id"):
            return "{}"
        launch_id = environment.get(LAUNCH_ID, "")
        launch = read_guardian_launch(home, launch_id) if launch_id else None
        if launch is None:
            return "{}"
        rule = hook_rule(launch.tool, "turnEnd")
        if not rule or event.get(rule[0]) != rule[1]:
            return "{}"
        # A window bound to a chat answers only that chat. Another one can inherit its launch ID.
        evidence = hook_rule(launch.tool, "threadEvidence")
        if launch.thread and evidence and event.get(evidence[2]) != launch.thread:
            return "{}"
        answer = _reminder(home, event, environment, launch)
        from legion.core._launch_writer import mark_turn

        # A reminder keeps the turn working. Both answers move the turn boundary.
        mark_turn(home, launch, event, working=bool(answer))
    except Exception:
        answer = {}
    return json.dumps(answer, separators=(",", ":"))


def _reminder(home: Path, event: Mapping[str, object], environment: Mapping[str, str], launch: GuardianLaunch) -> dict[str, str]:
    # A missing or non-boolean guard allows, so only an explicit first stop can block.
    if event.get("stop_hook_active") is not False:
        return {}
    try:
        from legion.core._stop_event import stop_raised

        if stop_raised(home):
            return {}

        import psutil

        from legion.services.stores import Stores

        # The budget starts when the process started, so startup and reading the input spend it too.
        deadline = psutil.Process().create_time() - time.time() + time.monotonic() + BUDGET_SECONDS
        return _decide(Stores(home), environment, deadline, launch)
    except Exception:
        return {}


def _decide(stores: Stores, environment: Mapping[str, str], deadline: float, launch: GuardianLaunch) -> dict[str, str]:
    home = stores.home
    from legion.core._place import find_place
    from legion.services.dispatch import attention, attention_reason
    from legion.services.installation._update import stale_skills

    stores.sessions.touch_conversation(launch.session_id, launch.conversation_id)
    if time.monotonic() >= deadline:
        return {}
    found = attention(home, find_repo_root(launch.repo), guardian=launch.guardian, budget_seconds=deadline - time.monotonic())
    if found.error:
        return {}
    reasons = []
    if reason := attention_reason(found):
        if found.collect:
            reason += " Then update your story and `## Needs you` if they are out of date."
        reasons.append(reason)
    if time.monotonic() >= deadline:
        return {}
    context_messages = ""
    try:
        launch_place = find_place(launch.repo, home) if launch.repo.is_dir() else None
        places = _session_places(stores.sessions, launch, launch_place)
        if (context_messages := _context_reason(stores, launch, places, launch_place)) and (versions := stale_skills(launch.tool, environment)):
            loaded, installed = versions
            context_messages += f"\nThis session loaded Legion skills {loaded}; {installed} is installed. Ask the owner to restart the session."
    except (OSError, RuntimeError, ValueError):
        pass  # A context error still permits an attention reminder.
    if context_messages and time.monotonic() < deadline:
        reasons.append(context_messages)
    # Last, so that its failure or a spent budget drops only this line.
    if (unsaved := _unsaved_reason(stores.sessions, launch, deadline)) and time.monotonic() < deadline:
        reasons.append(unsaved)
    return {"decision": "block", "reason": "\n".join(reasons)} if reasons else {}


# Work finished and the story or handoff was not saved after the latest close. A failed read says nothing.
def _unsaved_reason(sessions: SessionStore, launch: GuardianLaunch, deadline: float) -> str:
    from legion.services.dispatch import run_closed_since

    since, busy_seconds = launch.working_at, min(0.25, deadline - time.monotonic())
    if not since or busy_seconds <= 0:
        return ""
    try:
        closed_at = run_closed_since(sessions.home, guardian=launch.guardian, launch_id=launch.launch_id, since=since, busy_seconds=busy_seconds)
        if closed_at is None:
            return ""
        handoff = sessions.read_handoff(launch.session_id)
        if handoff.state in ("damaged", "unreadable"):
            return ""
        # A handoff that does not exist yet was not saved.
        saved = {"story": launch.story_at, "handoff": 0 if handoff.state == "missing" else handoff.path.stat().st_mtime}
    except Exception:
        return ""
    if not (missing := [name for name, at in saved.items() if at <= closed_at]):
        return ""
    return (
        f"Work finished, but your {' and your '.join(missing)} {'was' if len(missing) == 1 else 'were'} not saved since. "
        "If the story or `## Needs you` is out of date, save it now. If not, change nothing. End with your open question, if you have one."
    )


def _session_places(sessions: SessionStore, launch: GuardianLaunch, launch_place: Place | None) -> list[Place]:
    from legion.core._place import find_place
    from legion.services.sessions._reads import Reads

    places = {launch_place.key: launch_place} if launch_place else {}
    if launch.session_id:
        with suppress(OSError, RuntimeError, ValueError):
            for path in Reads(sessions, launch).places():
                if path.is_dir() and (launch_place is None or not same_path(path, launch_place.worktree)):
                    place = find_place(path, sessions.home)
                    places[place.key] = place
    return list(places.values())


def _context_reason(stores: Stores, launch: GuardianLaunch, places: list[Place], launch_place: Place | None) -> str:
    home = stores.home
    from legion.core._settings_io import SettingsError, load_or_empty
    from legion.core._settings_models import DEFAULT_REREAD_HOURS
    from legion.services.context._context import read_prompt, required_reads

    if not launch.session_id or stores.sessions.session_removed(launch.session_id):
        return ""
    hours = DEFAULT_REREAD_HOURS
    if owner_path_safe(settings_path(home), home):
        with suppress(SettingsError):
            hours = load_or_empty(home, references=False).reread_hours
    problems: list[str] = []
    calls = required_reads(stores, launch, places, hours=hours, launch_place=launch_place, problems=problems)
    if calls:
        problems.insert(0, read_prompt(calls))
    return "\n".join(problems)
