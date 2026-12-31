from dataclasses import dataclass

from legion.services.post._topic_data import (
    Binding,
    Capabilities,
    Channel,
    Mode,
)


@dataclass(frozen=True)
class ChannelSetup:
    name: str
    binding: Binding
    capabilities: Capabilities
    mode: Mode
    writer: str
    place: str
    options: dict[str, str]

    def configuration(self, channel_id: str) -> Channel:
        return Channel(
            id=channel_id,
            name=self.name,
            binding=self.binding,
            capabilities=self.capabilities,
            mode=self.mode,
            writer=self.writer,
            place=self.place,
            options=self.options,
        )
