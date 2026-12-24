# The turn-end hook finishes Telegram pairing and checks for pending runs and context rereads.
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
    PAIRING,
    Pairing,
    PAIRING_KIND,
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
        # A missing or non-boolean guard allows, so only an explicit first stop can block.
        if event.get("stop_hook_active") is not False or event.get("agent_id"):
            return "{}"
        import psutil

        # The budget starts when the process started, so startup and reading the input spend it too.
        deadline = psutil.Process().create_time() - time.time() + time.monotonic() + BUDGET_SECONDS
        launch_id = environment.get(LAUNCH_ID, "")
        launch = read_guardian_launch(home, launch_id) if launch_id else None
        if launch is None:
            return "{}"
        from legion.core._stop_event import stop_raised

        if stop_raised(home):
            return "{}"
        rule = hook_rule(launch.tool, "turnEnd")
        if not rule or event.get(rule[0]) != rule[1]:
            return "{}"

        from legion.services.stores import Stores

        answer = _decide(event, Stores(home), environment, deadline, launch)
    except Exception:
        answer = {}
    return json.dumps(answer, separators=(",", ":"))


def _decide(event: Mapping[str, object], stores: Stores, environment: Mapping[str, str], deadline: float, launch: GuardianLaunch) -> dict[str, str]:
    home = stores.home
    from legion.core._place import find_place
    from legion.services.channels import _channel
    from legion.services.channels._telegram import finish_pairing
    from legion.services.dispatch import attention, attention_reason
    from legion.services.installation._update import stale_skills

    stores.sessions.touch_conversation(launch.session_id, launch.conversation_id)
    pairing = environment.get(PAIRING, "")
    if (
        pairing
        and launch.pairing == Pairing("telegram", pairing)
        and environment.get(PAIRING_KIND) == "telegram"
        and not launch.channel
        and launch.tool == _channel.channel_descriptor("telegram").pairing_tool
    ):
        cwd = event.get("cwd")
        repo = find_repo_root(resolve_directory(Path(cwd if isinstance(cwd, str) and cwd else Path.cwd())))
        if same_path(find_repo_root(launch.repo), repo):
            result = finish_pairing(pairing, stores.guardians, launch.guardian)
            return {"systemMessage": result} if result else {}
    if time.monotonic() >= deadline:
        return {}
    found = attention(home, find_repo_root(launch.repo), guardian=launch.guardian, budget_seconds=deadline - time.monotonic())
    if found.error:
        return {}
    reasons = [reason] if (reason := attention_reason(found)) else []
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
    return {"decision": "block", "reason": "\n".join(reasons)} if reasons else {}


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
