from dataclasses import dataclass
from pathlib import Path

from legion.console import (
    Cell,
    Facts,
    Lines,
    Section,
    View,
)
from legion.console._page import Page
from legion.core._home import resolve_directory
from legion.host._channel_client import ChannelClient
from legion.host._program_data import ProgramAccess
from legion.services.post.letters import PostError


KEY_CHANGED = "The key was changed in another window."
_LEFT = "The channel stays. A new key can be made on its page."


@dataclass(frozen=True)
class KeyWait:
    connected: bool = False
    message: str = ""


class KeyPage:
    # A new key, shown only here, while Legion waits for the first call with it.

    def __init__(self, client: ChannelClient, *, color: bool) -> None:
        self.client = client
        self.color = color

    def show(self, title: Cell, name: str, access: ProgramAccess) -> KeyWait:
        result = KeyWait(message=_LEFT)

        def done() -> bool:
            nonlocal result
            try:
                channel = self.client.find(access.id)
            except PostError as error:
                result = KeyWait(message=str(error))
                return True
            if channel is None:
                result = KeyWait(message="This channel was deleted.")
            elif channel.key_issued != access.issued:
                result = KeyWait(message=KEY_CHANGED)
            elif channel.state == "connected":
                result = KeyWait(connected=True)
            elif channel.state == "expired":
                result = KeyWait(message="The key expired. Change the key to get a new one.")
            else:
                return False
            return True

        facts: dict[str, str | Cell] = {
            "Channel": Cell(name, role="channel"),
            "Address file": self._address_file(),
            "Key": Cell(access.key.get_secret_value(), role="owner"),
        }
        view = View(
            [
                Section(title),
                Lines([""]),
                Facts(facts, indent="  "),
                Lines(
                    [
                        "",
                        "  Put both into the settings of the program and start it. The file always",
                        "  holds the current address, because it can change after a restart.",
                        "",
                        "  The key is shown only now. Nobody can read it later.",
                        "  The program has ten minutes to make its first call.",
                        "",
                        Cell("  Waiting for the program…", role="low"),
                    ]
                ),
            ]
        )
        Page(view, color=self.color).watch(done)
        return result

    def _address_file(self) -> str:
        path = self.client.address_file
        home = resolve_directory(Path.home())
        return str(Path("~") / path.relative_to(home)) if path.is_relative_to(home) else str(path)
