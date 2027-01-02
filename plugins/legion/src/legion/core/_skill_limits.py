# Load limits and display data from the selected packaged tool skill.

from collections.abc import Callable, Iterable, Sequence
from functools import cache
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType
from typing import IO, Protocol, Self

from legion.core import _files
from legion.core._limit_hit import Hit
from legion.core._plugin import (
    UPDATE_PLUGIN,
    PackagedToolsError,
    packaged_skills,
    tool_file,
)


PROBE_SECONDS = 30
CLEANUP_SECONDS = 0.2
NOTICE_CHARACTERS = 300


@cache
def _load_script(script: Path) -> ModuleType:
    spec = spec_from_file_location(f"{script.parent.name}_{script.stem}", script)
    if spec is None or spec.loader is None:
        raise PackagedToolsError(UPDATE_PLUGIN)
    module = module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except (OSError, SyntaxError, ImportError, AttributeError):
        raise PackagedToolsError(UPDATE_PLUGIN) from None
    return module


def load_skill(tool: str, script: str, *names: str) -> ModuleType:
    module = _load_script(tool_file(tool, script))
    if not all(hasattr(module, name) for name in names):
        raise PackagedToolsError(UPDATE_PLUGIN)
    return module


def load_limits(tool: str, *names: str) -> ModuleType:
    return load_skill(tool, "limits.py", *names)


class OutputReader(Protocol):
    result: str | None
    session_id: str | None

    def __init__(self, on_hit: Callable[[Hit], None] | None = None) -> None: ...
    @classmethod
    def for_arguments(cls, arguments: Sequence[str]) -> Self | None: ...
    def read(self, stream: Iterable[bytes], sink: IO[bytes] | None = None) -> None: ...


def load_output_stream(tool: str) -> type[OutputReader] | None:
    script = getattr(load_limits(tool), "OUTPUT_STREAM", None)
    return load_skill(tool, script, "OutputStream").OutputStream if script is not None else None


# The skill's notice about saved member output, as one bounded line of plain text.
def read_notice(tool: str, output: Path) -> str | None:
    stream = load_output_stream(tool)
    if stream is None or not output.is_file():
        return None
    # The notice is only display text, so a reader that fails must not hold back a finished result.
    try:
        reader = stream()
        with _files.open_read(output) as lines:
            reader.read(lines)
    except Exception:
        return None
    # A reader may leave `notice` out. The text comes from a tool's output, so it is only data.
    text = getattr(reader, "notice", None)
    if not isinstance(text, str):
        return None
    plain = "".join(character for character in " ".join(text.split()) if character.isprintable())
    return (plain if len(plain) <= NOTICE_CHARACTERS else plain[: NOTICE_CHARACTERS - 1] + "…") or None


def tool_label(tool: str) -> str:
    if tool not in packaged_skills():
        return tool
    return load_limits(tool, "LABEL").LABEL
