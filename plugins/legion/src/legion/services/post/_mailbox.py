from pathlib import Path
from typing import Self

from pydantic import BaseModel, ConfigDict, Field

from legion.core._home import (
    guardian_profile,
    owner_path_safe,
    resolve_directory,
    same_path,
)
from legion.core._validate import project_issues
from legion.services.post._error import PostError
from legion.services.repository._repository import PROJECT_FILE


# The caller has already verified the address.
class Mailbox(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    repository: Path
    guardian: str = Field(pattern=r"^[a-z][a-z0-9-]*$")

    def resolved(self) -> Self:
        if not self.repository.is_absolute():
            raise ValueError("Post needs an absolute repository address")
        return self.model_copy(update={"repository": resolve_directory(self.repository)})

    def known(self, home: Path) -> Self:
        try:
            destination = self.resolved()
            project = destination.repository / PROJECT_FILE
            if guardian_profile(home, destination.guardian).is_file() and owner_path_safe(project, destination.repository) and not project_issues(project):
                return destination
        except (OSError, ValueError, RecursionError):
            pass
        raise PostError("Post needs a known destination Guardian and repository")

    def matches(self, other: "Mailbox") -> bool:
        return self.guardian == other.guardian and same_path(self.repository, other.repository)
