from collections.abc import Callable
from dataclasses import dataclass

from legion.console._page_entry import PageEntry
from legion.console._view import View


@dataclass(frozen=True)
class WidgetBook:
    entries: list[PageEntry]
    view: Callable[[str], View]
    context: str = ""
    open_detail: View | None = None  # The open row can disappear while its read reports why.
