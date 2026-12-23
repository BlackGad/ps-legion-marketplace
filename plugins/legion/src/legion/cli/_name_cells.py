from contextlib import suppress
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path

from legion.console import Cell
from legion.core import _validate
from legion.core._session import activity_text
from legion.core._settings_models import ToolDescriptor


@lru_cache(maxsize=32)
def _tool_descriptor(tool: str, root: Path) -> ToolDescriptor | None:
    with suppress(OSError, ValueError):
        return _validate.load_tool_descriptor(tool, root=root)
    return None


def account_cell(name: str, tool: str, *, current: bool = False, mate: bool = False, tool_in_columns: bool = False) -> Cell:
    descriptor = _tool_descriptor(tool, _validate.PLUGIN_ROOT) if tool else None
    parts: list[Cell] = []
    if mate:
        parts.extend([Cell("  "), Cell(" ", mark="pool_member", role="muted")])
    elif tool:
        parts.append(Cell(" ", mark="account", fallback="" if tool_in_columns else descriptor.title if descriptor else tool))
    parts.append(Cell(name))
    if current:
        parts.extend([Cell(" "), Cell(mark="current")])
    return Cell(
        parts=parts,
        role="muted" if mate else "tool",
        tool_color=descriptor.account_color if descriptor and not mate else None,
        tool_color_16=descriptor.account_color_16 if descriptor and not mate else None,
    )


def activity_cell(at: datetime | None, now: datetime) -> Cell:
    if at is None:
        return Cell("none", role="muted")
    return Cell(activity_text(at, now), role="recent" if now - at < timedelta(hours=1) else "muted")
