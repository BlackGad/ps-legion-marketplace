from typing import Literal

from pydantic import Field, SecretStr

from legion.services.post._topic_data import PostData


class PairRequest(PostData):
    action: Literal["start", "answer", "poll", "confirm", "again", "cancel"]
    session: str = ""
    id: str = Field(default="", pattern=r"^[a-z0-9-]+$", max_length=128)
    name: str = ""
    kind: str = ""
    replace: bool = False
    answer: SecretStr | None = None


class PairPage(PostData):
    session: str
    step: Literal["ask", "wait", "locked", "confirm", "connected", "closed", "error"] = "wait"
    text: str = ""
    label: str = ""
    secret: bool = False
    code: str = ""
    instructions: str = ""
    shown: str = ""
    address: str = ""
    person: str = ""
    place: str = ""
