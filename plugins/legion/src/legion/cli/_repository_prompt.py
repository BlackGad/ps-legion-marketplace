from collections.abc import Callable
from functools import partial
from pathlib import Path

from legion.console import (
    Action,
    Cell,
    Facts,
    Lines,
    Section,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page
from legion.core._place import repository_root
from legion.services.post.letters import PostError


class RepositoryPrompt:
    # Ask for a folder, show the repository it belongs to and save that one.

    def __init__(self, home: Path, *, color: bool) -> None:
        self.home = home
        self.color = color

    def ask(self, save: Callable[[Path], object]) -> bool:
        # Whether the owner chose a repository and it is saved. The folder stays in the field until then.
        entered = problem = ""
        found = Path()

        def check(value: str) -> None:
            nonlocal found
            found = self.find(value)

        while True:
            hint = Lines([Cell("  A folder on this computer, as a full path. Tab completes it.", role="muted")])
            view = View([Section("Repository"), hint], note=Cell(problem, role="danger") if problem else "")
            entered = Page(view, color=self.color).read(entered, prefill=True, validate=check, folders=True)
            if entered is None:
                return False
            facts = Facts({"Folder": entered.strip(), "Repository": Cell(str(found), role="id")}, indent="  ")
            choices = [
                Action("use", Cell("Use this repository", role="hint"), partial(str, "use"), enter="Use"),
                Action("change", Cell("Change the folder", role="hint"), partial(str, "change"), enter="Change"),
            ]
            choice = Page(View([Section("Repository"), facts]), [ActionGroup(choices)], color=self.color).choose(first=False)
            if choice is None or choice() != "use":
                continue
            try:
                save(found)
            except PostError as error:
                problem = str(error)
                continue
            return True

    def find(self, entered: str) -> Path:
        try:
            path = Path(entered.strip()).expanduser()
            if path.is_absolute():
                return repository_root(path, self.home)
        except (OSError, RuntimeError, ValueError):
            raise ValueError("This folder is not in a repository") from None
        raise ValueError("Enter the full path of a folder")
