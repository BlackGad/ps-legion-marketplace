import sys
from importlib.machinery import FileFinder
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from uuid import uuid4

from pydantic import Field, field_validator

from legion.core._plugin import NAME_PATTERN, PLUGIN_ROOT, skill_file
from legion.services.post._clean_text import short_name
from legion.services.post._part_source import PartSource
from legion.services.post._topic_data import Capabilities, PostData
from legion.services.post.skill import ChannelPart


class Kind(PostData):
    id: str = Field(pattern=f"^{NAME_PATTERN}$")
    name: str
    description: str
    capabilities: Capabilities
    part: str = Field(pattern=r"^[a-zA-Z_][a-zA-Z0-9_]*$")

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
                skill_file(folder / kind.part, "__init__.py")
                found[kind.id] = kind
            except (ValueError, OSError):
                continue
        return found

    def load(self, kind: Kind) -> ChannelPart:
        folder = self.root / "skills" / f"legion-{kind.id}" / kind.part
        path = skill_file(folder, "__init__.py")
        name = f"legion_channel_{uuid4().hex}"
        spec = spec_from_file_location(name, path, loader=PartSource(name, str(path)), submodule_search_locations=[name])
        if spec is None or spec.loader is None:
            raise ImportError
        module = module_from_spec(spec)
        # Give concurrent loads separate import paths, even for the same kind.
        sys.path_importer_cache[name] = FileFinder(str(folder), (PartSource, [".py"]))
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
            return module.Part()
        finally:
            sys.path_importer_cache.pop(name, None)
            for key in sys.modules.copy():
                if key == name or key.startswith(name + "."):
                    sys.modules.pop(key, None)
