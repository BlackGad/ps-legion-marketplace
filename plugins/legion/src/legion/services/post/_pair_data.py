from typing import Literal

from pydantic import Field, SecretStr

from legion.services.post._topic_data import ChannelId, PostData


class PairRequest(PostData):
    action: Literal["start", "install", "answer", "poll", "confirm", "again", "cancel"]
    session: str = ""
    id: ChannelId = ""
    name: str = ""
    kind: str = ""
    replace: bool = False
    answer: SecretStr | None = None


class PairPage(PostData):
    session: str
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
