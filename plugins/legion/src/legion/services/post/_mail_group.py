from dataclasses import dataclass, field

from legion.services.post._envelope import Envelope


@dataclass
class MailGroup:
    count: int = 0
    letters: list[Envelope] = field(default_factory=list)
