from pathlib import Path
from typing import Self

from pydantic import BaseModel, ConfigDict, Field

from legion.core._home import resolve_directory, same_path


# The caller has already verified the address.
class Mailbox(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    repository: Path
    guardian: str = Field(pattern=r"^[a-z][a-z0-9-]*$")

    def resolved(self) -> Self:
        if not self.repository.is_absolute():
            raise ValueError("Post needs an absolute repository address")
        return self.model_copy(update={"repository": resolve_directory(self.repository)})

    def matches(self, other: "Mailbox") -> bool:
        return self.guardian == other.guardian and same_path(self.repository, other.repository)
