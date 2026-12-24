from pathlib import Path

from legion.console import (
    Cell,
    Facts,
    Lines,
    Section,
    View,
)
from legion.console._page import Page
from legion.core._place import repository_root


class RepositoryPrompt:
    # Ask for a folder and show the repository it belongs to before it is used.

    def __init__(self, home: Path, *, color: bool) -> None:
        self.home = home
        self.color = color

    def ask(self) -> Path | None:
        view = View([Section("Repository"), Lines([Cell("  A folder on this computer, as a full path. Tab completes it.", role="muted")])])

        def check(value: str) -> None:
            self.find(value)

        entered = Page(view, color=self.color).read(validate=check, folders=True)
        if not entered:
            return None
        found = self.find(entered)
        confirm = View([Section("Repository"), Facts({"Folder": entered.strip(), "Repository": Cell(str(found), role="id")}, indent="  ")])
        action = Page(confirm, color=self.color).read(prompt="Press Enter to use this repository:")
        return found if action is not None else None

    def find(self, entered: str) -> Path:
        path = Path(entered.strip()).expanduser()
        if not path.is_absolute():
            raise ValueError("Enter the full path of a folder")
        try:
            return repository_root(path, self.home)
        except (OSError, RuntimeError, ValueError):
            raise ValueError("This folder is not in a repository") from None
