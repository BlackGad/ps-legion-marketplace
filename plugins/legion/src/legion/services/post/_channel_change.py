from typing import Literal

from pydantic import ValidationError

from legion.services.post._error import PostError
from legion.services.post._menu_change import MenuChange
from legion.services.post._topic_data import (
    Capabilities,
    Channel,
    Mode,
    PostData,
)


class CapabilitySwitch(PostData):
    group: Literal["incoming", "outgoing", "modes"]
    value: str
    on: bool


def switched(capabilities: Capabilities, switch: CapabilitySwitch) -> Capabilities:
    values = getattr(capabilities, switch.group)
    values = values | {switch.value} if switch.on else values - {switch.value}
    try:
        return Capabilities.model_validate(capabilities.model_dump() | {switch.group: values}, by_name=True)
    except ValidationError:
        raise PostError("Choose a capability of a channel") from None


class ChannelChange(PostData):
    # What the owner changed about a channel, applied to the channel as it is now.

    name: str | None = None
    mode: Mode | None = None
    capability: CapabilitySwitch | None = None
    menu: MenuChange | None = None
    ends: frozenset[str | None] = frozenset()  # The places the owner agreed to stop or take orders away from.

    def apply(self, channel: Channel, at: float = 0) -> Channel:
        if channel.binding and self.capability is not None:
            raise PostError("The skill sets this channel's capabilities", code="forbidden")
        capabilities = channel.capabilities if self.capability is None else switched(channel.capabilities, self.capability)
        mode = self.mode or channel.mode
        # The mode follows when its capability goes. A mode that the owner asked for stays and is checked.
        if self.mode is None and capabilities.modes and mode not in capabilities.modes:
            mode = next(iter(capabilities.modes))
        menu = channel.menu if self.menu is None else self.menu.apply(channel.menu, at)
        return channel.model_copy(update={"name": self.name or channel.name, "capabilities": capabilities, "mode": mode, "menu": menu})
