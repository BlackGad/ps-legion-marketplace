import json
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import replace
from pathlib import Path

from legion.core._atomic_write import atomic_write_bytes
from legion.core._home import resolve_directory
from legion.core._launch_record import GuardianLaunch, hook_rule, launch_path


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
        if launch.story:
            receipt.update(story=launch.story, storyAt=launch.story_at)
    path = launch_path(home, launch.launch_id)
    atomic_write_bytes(path, (json.dumps(receipt, separators=(",", ":")) + "\n").encode(), keep_mode=False)
    return path


# A turn of this window's chat began or ended. A subagent, or another chat that inherited the launch ID, changes nothing.
def mark_turn(home: Path, launch: GuardianLaunch, event: Mapping[str, object], *, working: bool) -> None:
    with suppress(OSError, ValueError):
        rule = hook_rule(launch.tool, "threadEvidence")
        thread = event.get(rule[2]) if rule else None
        if not event.get("agent_id") and (not launch.thread or thread in (None, launch.thread)):
            publish_launch(home, replace(launch, working=working))
