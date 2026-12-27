from typing import Literal

from pydantic import Field, SecretStr

from legion.services.post._topic_data import ChannelId, ChannelName, PostData


class PairRequest(PostData):
    action: Literal["start", "install", "answer", "poll", "confirm", "again", "cancel"]
    session: str = ""
    name: ChannelName | None = None
    kind: str = ""
    replace: ChannelId | None = None
    answer: SecretStr | None = None


class PairPage(PostData):
    session: str
    id: ChannelId | None = None
    step: Literal["packages", "ask", "wait", "locked", "confirm", "connected", "error"] = "wait"
    packages: list[str] = Field(default_factory=list)
    text: str = ""
    label: str = ""
    secret: bool = False
    code: str = ""
    instructions: str = ""
    shown: str = ""
    address: str = ""
    person: str = ""
    place: str = ""
