from collections.abc import Callable
from dataclasses import dataclass, field

from legion.console._page_entry import PageEntry
from legion.console._view import View


@dataclass(frozen=True)
class WidgetBook:
    entries: list[PageEntry]
    view: Callable[[str], View]
    context: str = ""
    closed_work: dict[str, str] = field(default_factory=dict)
    work_titles: dict[str, str] = field(default_factory=dict)
