import json
import re
from collections.abc import Mapping
from pathlib import Path

from pydantic import Field, field_validator

from legion.core._plugin import NAME_PATTERN, PLUGIN_ROOT, skill_file
from legion.services.post._channel_option import ChannelOption, channel_fields
from legion.services.post._clean_text import short_name
from legion.services.post._topic_data import Capabilities, PostData

_PACKAGE_NAME = r"[a-z0-9](?:[a-z0-9._-]*[a-z0-9])?"
_VERSION = r"[0-9][a-z0-9.!+_-]*"
_DEPENDENCY = re.compile(rf"{_PACKAGE_NAME}(?:\[{_PACKAGE_NAME}\])?=={_VERSION}", re.ASCII | re.IGNORECASE)


class Kind(PostData):
    id: str = Field(pattern=f"^{NAME_PATTERN}$")
    name: str
    description: str
    capabilities: Capabilities
    program: str = Field(pattern=r"^[a-zA-Z_][a-zA-Z0-9_]*$")
    options: str
    fields: dict[str, ChannelOption] = Field(default_factory=dict)
    schema_error: str = ""
    dependencies: list[str] = Field(default_factory=list, strict=True)

    def missing_secrets(self, secrets: Mapping[str, str]) -> list[str]:
        return [name for name, option in self.fields.items() if option.write_only and option.required and name not in secrets]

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
                kind = Kind.model_validate_json(skill_file(folder, "channel.json").read_bytes())  # file-ok: Legion's own package
                caps = kind.capabilities
                if folder.name != f"legion-{kind.id}" or not caps.modes or not (caps.incoming or caps.outgoing):
                    continue
                skill_file(folder, "SKILL.md")
                program = self.program(kind)
                try:
                    schema_path = skill_file(program, kind.options)
                    schema = json.loads(schema_path.read_bytes())  # file-ok: Legion's own package
                    fields = channel_fields(schema, schema_path)
                    kind = kind.model_copy(update={"fields": fields})
                except (ValueError, OSError):
                    kind = kind.model_copy(update={"schema_error": "Legion could not read this channel's options."})
                found[kind.id] = kind
            except (ValueError, OSError):
                continue
        return found

    def program(self, kind: Kind) -> Path:
        folder = self.root / "skills" / f"legion-{kind.id}" / kind.program
        return skill_file(folder, "__main__.py").parent
