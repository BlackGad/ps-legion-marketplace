from collections.abc import Callable
from pathlib import Path
from typing import Literal

from filelock import Timeout
from pydantic import BaseModel

from legion.core._home import channel_folder, message_folder
from legion.core._launch_record import GuardianLaunch
from legion.services.channels import _channel
from legion.services.channels._queue_files import ChannelMessage, folder_has_pending, read_messages


class ChannelBatch(BaseModel):
    channel: str
    kind: str
    receiver: Literal["running", "stopped"]
    messages: list[ChannelMessage]
    more: bool


def has_pending(home: Path, guardian: str, channel: str) -> bool:
    return bool(channel) and folder_has_pending(message_folder(home, guardian, channel))


def read_batch(home: Path, max_tokens: int | None, warn: Callable[[str], None], caller: GuardianLaunch | None) -> ChannelBatch:
    row = _channel.owned_channel(home, "channel", caller)
    assert caller is not None
    launch = caller
    descriptor = _channel.channel_descriptor(row.kind)
    state = descriptor.states.get(launch.tool)
    filename = descriptor.receiver_pid_files.get(launch.tool)
    running = state and filename and _channel.read_receiver(channel_folder(state.folder, row.id, home) / filename, home)
    try:
        batch = read_messages(message_folder(home, launch.guardian, row.id), max_tokens, warn=warn)
    except Timeout:
        raise _channel.ChannelError("channel is busy; try again") from None
    return ChannelBatch(channel=row.id, kind=row.kind, receiver="running" if running else "stopped", messages=batch.messages, more=batch.more)
