# Load limits and display data from the selected packaged tool skill.

from functools import cache
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType

from legion.core._plugin import (
    UPDATE_PLUGIN,
    PackagedToolsError,
    packaged_skills,
    skill_file,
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


def load_limits(tool: str, *functions: str) -> ModuleType:
    module = _load_script(tool_file(tool, "limits.py"))
    if not (
        isinstance(getattr(module, "CONFIG_ENV", None), str)
        and isinstance(getattr(module, "ARGUMENTS", None), tuple)
        and isinstance(getattr(module, "FRAMED", None), bool)
        and all(callable(getattr(module, name, None)) for name in ("read_pipe", *functions))
    ):
        raise PackagedToolsError(UPDATE_PLUGIN)
    return module


def limits_display(folder: Path) -> ModuleType:
    module = _load_script(skill_file(folder, "limits.py"))
    if not {"LABEL", "TITLE", "ICON", "BAR_WINDOWS", "BAR_SCOPES"} <= vars(module).keys():
        raise PackagedToolsError(UPDATE_PLUGIN)
    return module


def tool_label(tool: str, *, full: bool = False) -> str:
    folder = packaged_skills().get(tool)
    if folder is None:
        return tool
    display = limits_display(folder)
    return display.TITLE if full else display.LABEL
