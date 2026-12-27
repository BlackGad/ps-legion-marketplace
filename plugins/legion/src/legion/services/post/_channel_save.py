from dataclasses import dataclass

from legion.services.post._topic_data import Binding


@dataclass(frozen=True)
class ChannelSave:
    id: str
    previous: Binding | None = None
    warning: str = ""
