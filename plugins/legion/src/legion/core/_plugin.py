import json
import re
from pathlib import Path

from legion.core._home import owner_path_safe

DEFAULT_SOURCE = "BlackGad/ps-legion-marketplace"
NAME_PATTERN = r"[a-z][a-z0-9-]*"
UPDATE_PLUGIN = "Legion's packaged tools are out of date. Please update Legion and restart the session."

_module = Path(__file__).resolve()
_wheel_data = _module.parents[1] / "_plugin_data"
# A wheel bundles its resources inside the package. Editable installs and hooks use the plugin tree.
PLUGIN_ROOT = _wheel_data if _wheel_data.is_dir() else _module.parents[3]


# The installed code and its tool resources do not agree.
class PackagedToolsError(ValueError):
    pass


def packaged_skills(root: Path | None = None) -> dict[str, Path]:
    root = PLUGIN_ROOT if root is None else root
    try:
        skills: dict[str, Path] = {}
        for path in sorted((root / "skills").glob("legion-*/tool.json")):
            folder = path.parent
            tool = folder.name.removeprefix("legion-")
            if not re.fullmatch(NAME_PATTERN, tool):
                raise ValueError
            skill_file(folder, path.name)
            skill_file(folder, "SKILL.md")
            skills[tool] = folder
        if not skills:
            raise ValueError
        return skills
    except (OSError, ValueError):
        raise PackagedToolsError(UPDATE_PLUGIN) from None


def skill_file(folder: Path, name: str) -> Path:
    path = folder / name
    if path.parent != folder or not owner_path_safe(path, folder.parents[1]) or not path.is_file():
        raise PackagedToolsError(UPDATE_PLUGIN)
    return path


def tool_file(tool: str, name: str) -> Path:
    folder = packaged_skills().get(tool)
    if folder is None:
        raise PackagedToolsError(f"Tool {tool!r} is missing from Legion's packaged skills. Please run legion update and restart the session.")
    return skill_file(folder, name)


def read_channel_tool(path: Path) -> str:
    block, separator, _ = path.read_text(encoding="utf-8").partition("\n~~~")
    if not separator or not block.startswith("~~~json\n"):
        raise ValueError(f"missing JSON block in {path}")
    return block.removeprefix("~~~json\n")


def channel_pairing_tool(kind: str) -> str | None:
    # Session start runs without Pydantic. The generator validates the packaged references.
    folder = PLUGIN_ROOT / "skills" / f"legion-{kind}"
    try:
        descriptor = json.loads(skill_file(folder, "channel.json").read_bytes())
        if not isinstance(descriptor, dict) or descriptor.get("id") != kind:
            return None
        tools = []
        for path in (folder / "references/tools").glob("*.md"):
            if not owner_path_safe(path, PLUGIN_ROOT):
                return None
            reference = json.loads(read_channel_tool(path))
            if isinstance(reference, dict) and isinstance(reference.get("pairing"), dict):
                tools.append(path.stem)
        return tools[0] if len(tools) == 1 else None
    except (OSError, ValueError):
        return None
