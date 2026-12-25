import json
from pathlib import Path

from legion.core._atomic_write import atomic_write_bytes
from legion.core._home import resolve_directory
from legion.core._launch_record import GuardianLaunch, launch_path


def publish_launch(home: Path, launch: GuardianLaunch) -> Path:
    receipt: dict[str, str | bool | list[str]] = {"tool": launch.tool, "account": launch.account, "launchId": launch.launch_id}
    if launch.guardian:
        receipt.update(guardian=launch.guardian, repo=str(resolve_directory(launch.repo)), channel=launch.channel)
        if launch.channel_kind:
            receipt["channelKind"] = launch.channel_kind
        if launch.pairing is not None:
            receipt["pairing"] = [launch.pairing.kind, launch.pairing.channel]
        if launch.session_id:
            receipt["sessionId"] = launch.session_id
        if launch.conversation_id:
            receipt["conversationId"] = launch.conversation_id
        if launch.thread:
            receipt["thread"] = launch.thread
        if launch.hook_reported:
            receipt["hookReported"] = True
    path = launch_path(home, launch.launch_id)
    atomic_write_bytes(path, (json.dumps(receipt, separators=(",", ":")) + "\n").encode(), keep_mode=False)
    return path
