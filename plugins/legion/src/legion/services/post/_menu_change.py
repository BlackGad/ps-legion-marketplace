from pydantic import ValidationError

from legion.services.post._clean_text import one_line
from legion.services.post._error import PostError
from legion.services.post._topic_data import (
    REPORT_ACTIONS,
    MenuAction,
    MenuItem,
    PostData,
)

_DESCRIPTIONS = {
    "status": "How Legion is doing",
    "limits": "What is left on each account",
    "inbox": "Letters that wait",
}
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
        custom = self.description is not None or (old is not None and old.custom_description)
        values |= self.model_dump(include={"command", "description", "action", "text"}, exclude_none=True)
        values["custom_description"] = custom
        command = values.get("command")
        if not custom and isinstance(command, str):
            action = command if command in REPORT_ACTIONS else values.get("action", "message")
            text = values.get("text", "")
            preview = one_line(text) if isinstance(text, str) else ""
            if len(preview) > 120:
                preview = preview[:119].rstrip() + "…"
            values["description"] = _DESCRIPTIONS.get(str(action), preview or command)
        if any(item.command == values.get("command") and item.id != self.id for item in items):
            raise PostError("The menu already has this command")
        try:
            item = MenuItem.model_validate(values)
        except ValidationError:
            raise PostError("A command has up to 32 small letters, digits or underscores, and needs a description") from None
        if old is None or old.model_dump(include=_MEANING) != item.model_dump(include=_MEANING):
            item = item.model_copy(update={"changed_at": at})
        return [*items, item] if old is None else [item if saved is old else saved for saved in items]
