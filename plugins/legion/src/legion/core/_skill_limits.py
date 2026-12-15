# Load limits and display data from the selected packaged tool skill.

from functools import cache
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType

from legion.core._plugin import (
    UPDATE_PLUGIN,
    PackagedToolsError,
    packaged_skills,
    tool_file,
)


PROBE_SECONDS = 30
CLEANUP_SECONDS = 0.2


@cache
def _load_script(script: Path) -> ModuleType:
    spec = spec_from_file_location(f"{script.parent.name}_limits", script)
    if spec is None or spec.loader is None:
        raise PackagedToolsError(UPDATE_PLUGIN)
    module = module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except (OSError, SyntaxError, ImportError, AttributeError):
        raise PackagedToolsError(UPDATE_PLUGIN) from None
    return module


def load_limits(tool: str, *names: str) -> ModuleType:
    module = _load_script(tool_file(tool, "limits.py"))
    if not all(hasattr(module, name) for name in names):
        raise PackagedToolsError(UPDATE_PLUGIN)
    return module


def tool_label(tool: str, *, full: bool = False) -> str:
    if tool not in packaged_skills():
        return tool
    name = "TITLE" if full else "LABEL"
    return getattr(load_limits(tool, name), name)
