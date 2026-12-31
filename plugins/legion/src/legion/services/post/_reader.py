from dataclasses import dataclass
from pathlib import Path

from legion.services.post._mailbox import Mailbox


@dataclass(frozen=True)
class Reader:
    guardian: str
    session: str
    conversation: str
    repositories: frozenset[Path] = frozenset()

    @property
    def mailboxes(self) -> list[str]:
        return [Mailbox(guardian=self.guardian).key, *(Mailbox(repository=path).key for path in self.repositories)]
