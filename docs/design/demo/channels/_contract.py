"""What a channel skill tells Legion. General code reads only this."""
from dataclasses import dataclass, field


@dataclass
class Channel:
    id: str
    name: str
    color: str
    summary: str
    key_name: str
    key_question: str
    key_steps: list[str]
    code_hint: str
    try_hint: str
    topics: bool = False
    legion_makes_key: bool = False  # the person names the program and gives it a key, instead of bringing one
    incoming: bool = True
    outgoing: bool = True
    orders: bool = True
    demo_address: str = ""
    demo_sender: str = ""
    permissions: list[str] = field(init=False)

    def __post_init__(self) -> None:
        self.permissions = [name for name in ("incoming", "outgoing", "orders") if getattr(self, name)]
