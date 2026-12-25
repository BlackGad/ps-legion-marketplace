import os
from pathlib import Path
from typing import Annotated, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)

from legion.core._home import GUARDIAN_ID_PATTERN, owner_path_safe, resolve_directory
from legion.core._place import find_place
from legion.core._validate import project_issues
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.post._error import PostError
from legion.services.repository._repository import PROJECT_FILE

GuardianName = Annotated[str, Field(pattern=rf"^{GUARDIAN_ID_PATTERN}$")]


class Mailbox(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    guardian: GuardianName | None = None
    repository: Path | None = None

    @model_validator(mode="after")
    def absolute_repository(self) -> Self:
        if self.repository is not None and not self.repository.is_absolute():
            raise ValueError("Post needs an absolute repository path")
        return self

    @property
    def key(self) -> str:
        if self.guardian is not None:
            return f"guardian:{self.guardian}"
        if self.repository is None:
            return ""
        return f"repository:{os.path.normcase(str(self.repository))}"

    def known(self, guardians: GuardianStore) -> Self:
        try:
            if self.guardian is not None:
                if guardians.guardian_profile(self.guardian).is_file():
                    return self
                raise ValueError
            if self.repository is None:
                raise ValueError
            root = resolve_directory(find_place(self.repository, guardians.home).main)
            project = root / PROJECT_FILE
            if owner_path_safe(project, root) and not project_issues(project):
                return self.model_copy(update={"repository": root})
        except (OSError, ValueError, RecursionError):
            pass
        raise PostError("Post needs a known destination")
