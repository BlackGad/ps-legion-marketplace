from contextlib import suppress
from pathlib import Path


from legion.core._settings_models import (
    ChannelDescriptor,
    PersonalisationSettings,
    ToolDescriptor,
    placement,
)
from legion.core._validate import (
    Problem,
    finding,
)
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.lifecycle import _targets

from pydantic import BaseModel


class ChannelStatus(BaseModel, frozen=True):
    id: str
    kind: str
    guardian: str
    tools: list[str]


def channel_token_warnings(home: Path, settings: PersonalisationSettings | None, tools: list[ToolDescriptor], channels: list[ChannelDescriptor]) -> list[str]:
    config_dirs: dict[str, list[Path]] = {}
    for tool in tools:
        if folder := _targets.default_folder(home, tool):
            config_dirs.setdefault(tool.id, []).append(folder)
    if settings is not None:
        for agent in settings.agents:
            if placement(agent) == "local":
                config_dirs.setdefault(agent.tool, []).append(_targets.account_folder(home, agent))
    seen: set[str] = set()
    warnings = []
    for channel in channels:
        for tool_id, state in channel.states.items():
            for config in config_dirs.get(tool_id, []):
                folder = config / state.folder
                token = folder / state.token_file
                if token.is_file() and (key := _targets.folder_key(folder)) not in seen:
                    seen.add(key)
                    warnings.append(f"{token} holds a bot token outside Legion's channel folders. A second poller can steal messages. Move it into ~/.legion/channels/{channel.id}/<id>/ or delete it.")
    return warnings


def channel_status(
    settings: PersonalisationSettings | None, guardian_ids: list[str], problems: list[Problem], kinds: list[ChannelDescriptor] | None, *, show_rows: bool, guardians: GuardianStore
) -> list[ChannelStatus]:
    if settings is None:
        return []
    support = {kind.id: list(kind.tools) for kind in kinds or []}
    channels = []
    for index, channel in enumerate(settings.channels):
        known = channel.guardian in guardian_ids
        if not known:
            # Keep bindings to a known Guardian whose profile needs repair.
            with suppress(OSError, ValueError):
                known = guardians.guardian_profile(channel.guardian).parent.is_dir()
            owner = "no usable Guardian profile"
            fix = f"Set guardian to the ID of an existing Guardian, or run legion channel remove --id {channel.id}"
            if known:
                owner = f"Guardian {channel.guardian} has no usable profile"
                fix = "Restore this Guardian's profile.md"
            problems.append(finding(f"personalisation.json channels[{index}].guardian (channel {channel.id}): {owner}", fix))
        if show_rows and known:
            kind = channel.kind if kinds is not None else "unknown"
            channels.append(ChannelStatus(id=channel.id, kind=kind, guardian=channel.guardian, tools=support.get(kind, [])))
    return channels
