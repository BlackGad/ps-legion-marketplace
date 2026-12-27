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
    item_message: bool = False  # A Message item of the menu. It also goes to a followed place.
    gone: bool = False  # An entry was chosen that the menu no longer has.
    changed_at: float = 0  # When the chosen item got this meaning. An older choice meant something else.

    @classmethod
    def read(cls, channel: Channel, message: OutsideMessage, manifest: Manifest) -> "MenuChoice":
        if message.edits is not None:
            return cls(manifest)
        command = message.menu
        if command is None and (typed := _TYPED.fullmatch(manifest.text.strip())):
            command = typed[1]
        if command is None or manifest.parts or not channel.has_menu:
            return cls(manifest)
        item = next((item for item in channel.menu if item.command == command), None)
        if message.menu is not None and item is None and command not in REPORT_ACTIONS:
            return cls(manifest, gone=True)
        # A reserved command means the same with and without an item.
        changed_at = item.changed_at if item is not None and command not in REPORT_ACTIONS else 0
        # A tap says only the command. Typed text stays as it was written.
        fallback = manifest if message.menu is None else Manifest(text=f"/{command}")
        action = command if command in REPORT_ACTIONS else item.action if item else None
        # Only the owner's own choice shows the owner's accounts and letters.
        if action is not None and action != "message" and message.own_word:
            return cls(manifest, report=action, changed_at=changed_at)
        if item is not None and item.action == "message":
            prepared = Manifest(text=item.text) if item.text.strip() else fallback
            return cls(prepared, item_message=True, changed_at=changed_at)
        return cls(fallback, changed_at=changed_at)
