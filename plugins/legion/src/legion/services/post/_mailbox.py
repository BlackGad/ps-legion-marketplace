import os
from pathlib import Path
from typing import Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)

from legion.core._home import owner_path_safe, resolve_directory
from legion.core._place import find_place
from legion.core._validate import project_issues
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.post._error import PostError
from legion.services.repository._repository import PROJECT_FILE


class Mailbox(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    guardian: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9-]*$")
    repository: Path | None = None

    @model_validator(mode="after")
    def has_address(self) -> Self:
        if self.repository is None and self.guardian is None:
            raise ValueError("Post needs a Guardian or repository")
        if self.repository is not None and not self.repository.is_absolute():
            raise ValueError("Post needs an absolute repository path")
        return self

    @property
    def key(self) -> str:
        if self.guardian is not None:
            return f"guardian:{self.guardian}"
        assert self.repository is not None
        return f"repository:{os.path.normcase(str(self.repository))}"

    def known(self, guardians: GuardianStore) -> Self:
        try:
            if self.guardian is not None:
                if guardians.guardian_profile(self.guardian).is_file():
                    return self
                raise ValueError
            assert self.repository is not None
            root = resolve_directory(find_place(self.repository, guardians.home).main)
            project = root / PROJECT_FILE
            if owner_path_safe(project, root) and not project_issues(project):
                return self.model_copy(update={"repository": root})
        except (OSError, ValueError, RecursionError):
            pass
        raise PostError("Post needs a known destination")
