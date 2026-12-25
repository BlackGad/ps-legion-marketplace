from pydantic import ValidationError

from legion.services.post._error import PostError
from legion.services.post._topic_data import (
    REPORT_ACTIONS,
    MenuAction,
    MenuItem,
    PostData,
)


class MenuChange(PostData):
    # What the owner changed about one menu item, applied to the menu as it is now.

    command: str
    add: bool = False
    remove: bool = False
    rename: str | None = None
    description: str | None = None
    action: MenuAction | None = None
    text: str | None = None  # Empty text clears it.

    def apply(self, items: tuple[MenuItem, ...]) -> tuple[MenuItem, ...]:
        old = next((item for item in items if item.command == self.command), None)
        if self.remove:
            return tuple(item for item in items if item is not old)
        if self.add and old is not None:
            raise PostError("The menu already has this command")
        if not self.add and old is None:
            raise PostError("This menu item was deleted.", code="missing")
        command = self.rename or self.command
        if command != self.command and any(item.command == command for item in items):
            raise PostError("The menu already has this command")
        values: dict[str, object] = old.model_dump() if old is not None else {}
        values |= self.model_dump(include={"description", "action", "text"}, exclude_none=True)
        values["command"] = command
        if command in REPORT_ACTIONS:
            values["action"] = command
        try:
            item = MenuItem.model_validate(values)
        except ValidationError:
            raise PostError("A command has up to 32 small letters, digits or underscores, and needs a description") from None
        return (*items, item) if old is None else tuple(item if saved is old else saved for saved in items)
