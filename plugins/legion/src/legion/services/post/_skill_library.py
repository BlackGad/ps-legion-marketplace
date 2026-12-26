import re
from pathlib import Path

from pydantic import Field, field_validator

from legion.core._plugin import NAME_PATTERN, PLUGIN_ROOT, skill_file
from legion.services.post._clean_text import short_name
from legion.services.post._topic_data import Capabilities, PostData

_PACKAGE_NAME = r"[a-z0-9](?:[a-z0-9._-]*[a-z0-9])?"
_VERSION = (
    r"v?(?:[0-9]+!)?[0-9]+(?:\.[0-9]+)*"
    r"(?:[._-]?(?:a|b|c|rc|alpha|beta|pre|preview)[._-]?[0-9]*)?"
    r"(?:-[0-9]+|[._-]?(?:post|rev|r)[._-]?[0-9]*)?"
    r"(?:[._-]?dev[._-]?[0-9]*)?(?:\+[a-z0-9]+(?:[._-][a-z0-9]+)*)?"
)
_DEPENDENCY = re.compile(rf"{_PACKAGE_NAME}(?:\[{_PACKAGE_NAME}\])?=={_VERSION}", re.ASCII | re.IGNORECASE)


class Kind(PostData):
    id: str = Field(pattern=f"^{NAME_PATTERN}$")
    name: str
    description: str
    capabilities: Capabilities
    program: str = Field(pattern=r"^[a-zA-Z_][a-zA-Z0-9_]*$")
    dependencies: list[str] = Field(default_factory=list, strict=True)

    @field_validator("dependencies")
    @classmethod
    def pinned(cls, values: list[str]) -> list[str]:
        if any(not _DEPENDENCY.fullmatch(value) for value in values):
            raise ValueError("Use a package name and an exact version")
        return values

    @field_validator("name", "description")
    @classmethod
    def label(cls, value: str) -> str:
        if not (label := short_name(value)):
            raise ValueError("Choose a label")
        return label


class SkillLibrary:
    def __init__(self, root: Path = PLUGIN_ROOT) -> None:
        self.root = root

    def kinds(self) -> dict[str, Kind]:
        found = {}
        for folder in sorted((self.root / "skills").glob("legion-*")):
            try:
                kind = Kind.model_validate_json(skill_file(folder, "channel.json").read_bytes())
                caps = kind.capabilities
                if folder.name != f"legion-{kind.id}" or not caps.modes or not (caps.incoming or caps.outgoing):
                    continue
                skill_file(folder, "SKILL.md")
                self.program(kind)
                found[kind.id] = kind
            except (ValueError, OSError):
                continue
        return found

    def program(self, kind: Kind) -> Path:
        folder = self.root / "skills" / f"legion-{kind.id}" / kind.program
        return skill_file(folder, "__main__.py").parent
