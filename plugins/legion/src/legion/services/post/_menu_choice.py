import re
from dataclasses import dataclass

from legion.services.post._manifest import Manifest
from legion.services.post._topic_data import (
    COMMAND_PATTERN,
    REPORT_ACTIONS,
    Channel,
    OutsideMessage,
    ReportAction,
)

_TYPED = re.compile(f"/({COMMAND_PATTERN})")


@dataclass(frozen=True)
class MenuChoice:
    # What a message that may choose from the menu means.

    manifest: Manifest  # What goes on as a letter.
    report: ReportAction | None = None  # Legion answers this itself, so no letter goes on.
    prepared: bool = False  # The text that the owner prepared. It also goes where nobody reads.

    @classmethod
    def read(cls, channel: Channel, message: OutsideMessage, manifest: Manifest) -> "MenuChoice":
        command = message.menu
        if command is None and (typed := _TYPED.fullmatch(manifest.text.strip())):
            command = typed[1]
        if command is None or manifest.parts or not channel.has_menu:
            return cls(manifest)
        item = next((item for item in channel.menu if item.command == command), None)
        # Only the owner's own choice shows the owner's accounts and letters.
        own = not message.forwarded and message.sender is None
        action = command if command in REPORT_ACTIONS else item.action if item else None
        if action is not None and action != "message" and own:
            return cls(manifest, report=action)
        if item is not None and item.action == "message" and item.text.strip():
            return cls(Manifest(text=item.text), prepared=True)
        return cls(manifest if manifest.text.strip() else Manifest(text=f"/{command}"))
