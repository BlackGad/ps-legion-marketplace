from pydantic import ValidationError

from legion.services.post._error import PostError
from legion.services.post._topic_data import (
    MenuAction,
    MenuItem,
    PostData,
)

_MEANING = {"command", "action", "text"}


class MenuChange(PostData):
    # What the owner changed about one menu item, applied to the menu as it is now.

    id: str  # The item. A new ID when the item is added.
    add: bool = False
    remove: bool = False
    command: str | None = None
    description: str | None = None
    action: MenuAction | None = None
    text: str | None = None  # Empty text clears it.

    def apply(self, items: list[MenuItem], at: float) -> list[MenuItem]:
        old = next((item for item in items if item.id == self.id), None)
        if old is None and not self.add:
            raise PostError("This menu item was deleted.", code="missing")
        if self.remove:
            return [item for item in items if item is not old]
        values: dict[str, object] = old.model_dump() if old is not None else {"id": self.id}
        values |= self.model_dump(include={"command", "description", "action", "text"}, exclude_none=True)
        if any(item.command == values.get("command") and item.id != self.id for item in items):
            raise PostError("The menu already has this command")
        try:
            item = MenuItem.model_validate(values)
        except ValidationError:
            raise PostError("A command has up to 32 small letters, digits or underscores, and needs a description") from None
        if old is None or old.model_dump(include=_MEANING) != item.model_dump(include=_MEANING):
            item = item.model_copy(update={"changed_at": at})
        return [*items, item] if old is None else [item if saved is old else saved for saved in items]
