import json
import time
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import replace
from pathlib import Path

from legion.core._atomic_write import atomic_write_bytes, retry_busy
from legion.core._home import resolve_directory
from legion.core._launch_record import (
    GuardianLaunch,
    hook_rule,
    launch_path,
    read_guardian_launch,
)


def publish_launch(home: Path, launch: GuardianLaunch) -> Path:
    receipt: dict[str, str | bool | float] = {"tool": launch.tool, "account": launch.account, "launchId": launch.launch_id}
    if launch.guardian:
        receipt.update(guardian=launch.guardian, repo=str(resolve_directory(launch.repo)))
        if launch.session_id:
            receipt["sessionId"] = launch.session_id
        if launch.conversation_id:
            receipt["conversationId"] = launch.conversation_id
        if launch.thread:
            receipt["thread"] = launch.thread
        if launch.hook_reported:
            receipt["hookReported"] = True
        if launch.working is not None:
            receipt["working"] = launch.working
        if launch.working_at:
            receipt["workingAt"] = launch.working_at
        if launch.turn:
            receipt["turn"] = launch.turn
        if launch.story_on:
            receipt["storyOn"] = True
        if launch.story:
            receipt.update(story=launch.story, storyAt=launch.story_at)
    path = launch_path(home, launch.launch_id)
    data = (json.dumps(receipt, separators=(",", ":")) + "\n").encode()
    retry_busy(lambda: atomic_write_bytes(path, data, keep_mode=False))
    return path


# The receipt read again right before a change, so that the change writes only its own fields. None: the window closed or
# another launch stands there. There is no lock: a write between this read and the change can still be lost.
def current_launch(home: Path, launch: GuardianLaunch) -> GuardianLaunch | None:
    found = read_guardian_launch(home, launch.launch_id, strict_io=True)
    same = found is not None and (found.guardian, found.session_id, found.conversation_id) == (launch.guardian, launch.session_id, launch.conversation_id)
    return found if same else None


# A turn of this window's chat began or ended. A subagent, another chat that inherited the launch ID, or input without a chat changes nothing.
def mark_turn(home: Path, launch: GuardianLaunch, event: Mapping[str, object], *, working: bool, began: float | None = None) -> None:
    with suppress(OSError, ValueError):
        rule = hook_rule(launch.tool, "threadEvidence")
        thread = event.get(rule[2]) if rule else None
        now = current_launch(home, launch)
        if now is None or event.get("agent_id") or not isinstance(thread, str) or not thread or now.thread not in ("", thread):
            return
        turn = event.get("turn_id")
        turn = turn if isinstance(turn, str) else ""
        # A prompt hook can run in the background and arrive after the end of its own turn.
        if began is not None and now.working_at > began:
            return
        if event.get("hook_event_name") == "Interrupt" and turn and now.turn not in ("", turn):
            return
        publish_launch(home, replace(now, working=working, working_at=time.time(), turn=turn if working else now.turn))
