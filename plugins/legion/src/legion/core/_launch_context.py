# Guardian guidance shared by the standard-library-only start hook and the context pack.

from pathlib import Path

from legion.core._home import guardian_profile
from legion.core._launch_record import GuardianLaunch
from legion.core._plugin import channel_pairing_tool

READ_CONTEXT = "Read your launch context with the context tool or `legion mcp context`. Follow next through every page."


def guardian_text(home: Path, launch: GuardianLaunch) -> str:
    if launch.channel:
        channel = f"Connected channel: {launch.channel}."
    elif launch.pairing and launch.tool == channel_pairing_tool(launch.pairing[0]):
        kind, name = launch.pairing
        channel = f"Pairing channel {name}. Use legion-{kind} to finish pairing."
    else:
        channel = "Console only: no channel connected."
    return f"You are Guardian {launch.guardian}; profile: {guardian_profile(home, launch.guardian)}\n{channel}"
