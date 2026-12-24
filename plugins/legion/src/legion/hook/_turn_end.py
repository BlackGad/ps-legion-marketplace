# The turn-end hook finishes Telegram pairing and checks for pending runs and context rereads.
# Anything unclear, late or marked for shutdown allows the turn to end.

import json
import time
from collections.abc import Mapping
from contextlib import suppress
from pathlib import Path

import psutil

from legion.core._context import read_prompt, required_reads
from legion.core._home import (
    find_repo_root,
    owner_path_safe,
    resolve_directory,
    same_path,
    settings_path,
)
from legion.core._launch_record import (
    LAUNCH_ID,
    PAIRING,
    PAIRING_KIND,
    GuardianLaunch,
    hook_rule,
    is_member,
    read_guardian_launch,
)
from legion.core._place import Place, find_place
from legion.core._reads import Reads
from legion.core._session_store import (
    list_sessions,
    read_thread,
    session_removed,
    touch_session,
)
from legion.core._settings_io import SettingsError, load_or_empty
from legion.core._settings_models import DEFAULT_REREAD_HOURS
from legion.core._stop_event import stop_raised
from legion.services.channels import _channel
from legion.services.channels._telegram import finish_pairing
from legion.services.dispatch import attention, attention_reason
from legion.services.installation._update import stale_skills

BUDGET_SECONDS = 3.0


def turn_end(text: str, home: Path, environment: Mapping[str, str]) -> str:
    # The budget starts when the process started, so startup and reading the input spend it too.
    deadline = psutil.Process().create_time() - time.time() + time.monotonic() + BUDGET_SECONDS
    try:
        answer = _decide(text, resolve_directory(home), environment, deadline)
    except Exception:
        answer = {}
    return json.dumps(answer, separators=(",", ":"))


def _decide(text: str, home: Path, environment: Mapping[str, str], deadline: float) -> dict[str, str]:
    event = json.loads(text)
    if not isinstance(event, dict) or is_member(environment):
        return {}
    # A missing or non-boolean guard allows, so only an explicit first stop can block.
    if event.get("stop_hook_active") is not False or event.get("agent_id"):
        return {}
    launch_id = environment.get(LAUNCH_ID, "")
    launch = read_guardian_launch(home, launch_id) if launch_id else _open_chat_launch(home, event, deadline)
    if launch is None or stop_raised(home):
        return {}
    rule = hook_rule(launch.tool, "turnEnd")
    if not rule or event.get(rule[0]) != rule[1]:
        return {}
    touch_session(home, launch.session_id)
    pairing = environment.get(PAIRING, "")
    if pairing and launch.pairing == ("telegram", pairing) and environment.get(PAIRING_KIND) == "telegram" and not launch.channel and launch.tool == _channel._descriptor("telegram").pairing_tool:
        cwd = event.get("cwd")
        repo = find_repo_root(resolve_directory(Path(cwd if isinstance(cwd, str) and cwd else Path.cwd())))
        if same_path(find_repo_root(launch.repo), repo):
            result = finish_pairing(pairing, home, launch.guardian)
            return {"systemMessage": result} if result else {}
    if time.monotonic() >= deadline:
        return {}
    launch_place = find_place(launch.repo, home) if launch.repo.is_dir() else None
    places = _session_places(home, launch, launch_place)
    reasons = []
    for place in places:
        found = attention(home, place.worktree, budget_seconds=deadline - time.monotonic())
        if found.error:
            return {}
        if reason := attention_reason(found):
            reasons.append(reason)
    if time.monotonic() >= deadline:
        return {}
    context_messages = ""
    try:
        if (context_messages := _context_reason(home, launch, places, launch_place)) and (versions := stale_skills(launch.tool, environment)):
            loaded, installed = versions
            context_messages += f"\nThis session loaded Legion skills {loaded}; {installed} is installed. Ask the owner to restart the session."
    except (OSError, RuntimeError, ValueError):
        pass  # A context error still permits an attention reminder.
    if context_messages and time.monotonic() < deadline:
        reasons.append(context_messages)
    return {"decision": "block", "reason": "\n".join(reasons)} if reasons else {}


def _open_chat_launch(home: Path, event: Mapping[str, object], deadline: float) -> GuardianLaunch | None:
    # The hook ID can only find a session already bound to that tool's conversation.
    if event.get("stopReason") == "end_turn":
        thread = event.get("sessionId")
    elif event.get("hook_event_name") == "Stop":
        thread = event.get("session_id")
    else:
        return None
    if not isinstance(thread, str) or not thread or time.monotonic() >= deadline:
        return None
    match = None
    for session in list_sessions(home, lambda _: None):
        if time.monotonic() >= deadline:
            return None
        if not session.open_launch_id or session.tool not in ("claude", "codex", "copilot"):
            continue
        rule = hook_rule(session.tool, "turnEnd")
        if rule and event.get(rule[0]) == rule[1]:
            with suppress(ValueError):
                if read_thread(home, session.id) == thread:
                    if match is not None:
                        return None
                    match = GuardianLaunch.from_open_chat(session)
    return match


def _session_places(home: Path, launch: GuardianLaunch, launch_place: Place | None) -> list[Place]:
    places = {launch_place.key: launch_place} if launch_place else {}
    if launch.session_id:
        with suppress(OSError, RuntimeError, ValueError):
            for path in Reads(home, launch).places():
                if path.is_dir() and (launch_place is None or not same_path(path, launch_place.worktree)):
                    place = find_place(path, home)
                    places[place.key] = place
    return list(places.values())


def _context_reason(home: Path, launch: GuardianLaunch, places: list[Place], launch_place: Place | None) -> str:
    if not launch.session_id or session_removed(home, launch.session_id):
        return ""
    hours = DEFAULT_REREAD_HOURS
    if owner_path_safe(settings_path(home), home):
        with suppress(SettingsError):
            hours = load_or_empty(home, references=False).reread_hours
    problems: list[str] = []
    calls = required_reads(home, launch, places, hours=hours, launch_place=launch_place, problems=problems)
    if calls:
        problems.insert(0, read_prompt(calls))
    return "\n".join(problems)
