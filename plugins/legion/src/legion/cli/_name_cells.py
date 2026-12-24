from collections.abc import Iterable
from contextlib import suppress
from datetime import datetime, timedelta

from legion.console import Cell
from legion.core import _validate
from legion.core._settings_models import ToolDescriptor
from legion.services.sessions._session import activity_text


def account_tools(tools: Iterable[str]) -> dict[str, ToolDescriptor | None]:
    descriptors = {}
    for tool in dict.fromkeys(tools):
        if tool:
            with suppress(OSError, ValueError):
                descriptors[tool] = _validate.load_tool_descriptor(tool)
    return descriptors


def account_cell(name: str, tool: str, descriptor: ToolDescriptor | None, *, current: bool = False, mate: bool = False, tool_in_columns: bool = False) -> Cell:
    parts: list[Cell] = []
    if mate:
        parts.extend([Cell("  "), Cell(" ", mark="pool_member", role="muted")])
    parts.append(Cell(name))
    if current:
        parts.extend([Cell(" "), Cell(mark="current")])
    return Cell(
        " " if tool and not mate else "",
        parts=parts,
        mark="account" if tool and not mate else None,
        fallback="" if tool_in_columns else descriptor.title if descriptor else tool,
        role="muted" if mate else "tool",
        tool_color=descriptor.account_color if descriptor and not mate else None,
        tool_color_16=descriptor.account_color_16 if descriptor and not mate else None,
    )


def activity_cell(at: datetime | None, now: datetime) -> Cell:
    if at is None:
        return Cell("none", role="muted")
    return Cell(activity_text(at, now), role="recent" if now - at < timedelta(hours=1) else "muted")
