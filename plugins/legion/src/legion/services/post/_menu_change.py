from pydantic import ValidationError

from legion.services.post._clean_text import one_line
from legion.services.post._error import PostError
from legion.services.post._topic_data import (
    DASHBOARD_MENU_TEXT,
    REPORT_ACTIONS,
    MenuAction,
    MenuItem,
    PostData,
)

_DESCRIPTIONS = {
    "status": "How Legion is doing",
    "limits": "What is left on each account",
    "inbox": "Letters that wait",
    "dashboard": DASHBOARD_MENU_TEXT,
}
_MEANING = {"command", "action", "text"}


def default_description(command: str, action: str, text: str) -> str:
    preview = one_line(text)
    if len(preview) > 120:
        preview = preview[:119].rstrip() + "…"
    return _DESCRIPTIONS.get(command if command in REPORT_ACTIONS else action, preview or command)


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
        command = self.command if self.command is not None else old.command if old is not None else None
        uses_default = old is None or old.description == default_description(old.command, old.action, old.text)
        if self.description is None and uses_default and command is not None:
            values["description"] = default_description(command, str(values.get("action", "message")), str(values.get("text", "")))
        if any(item.command == values.get("command") and item.id != self.id for item in items):
            raise PostError("The menu already has this command")
        try:
            item = MenuItem.model_validate(values)
        except ValidationError:
            raise PostError("A command has up to 32 small letters, digits or underscores, and needs a description") from None
        if old is None or old.model_dump(include=_MEANING) != item.model_dump(include=_MEANING):
            item = item.model_copy(update={"changed_at": at})
        return [*items, item] if old is None else [item if saved is old else saved for saved in items]
