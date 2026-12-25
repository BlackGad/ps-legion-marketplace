import re
from collections.abc import Callable
from functools import partial
from uuid import uuid4

from legion.reports._channel_view import MENU_ACTIONS, field
from legion.cli._page_helpers import (
    PageStep,
    attempt,
    choose_option,
    read_name,
    row_of,
)
from legion.console import (
    Action,
    Cell,
    DangerBox,
    Section,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page, confirm_danger
from legion.console._text_page import TextPage
from legion.host._channel_client import ChannelClient
from legion.services.post.channels import (
    ChannelChange,
    ChannelOverview,
    COMMAND_PATTERN,
    MenuChange,
    MenuItem,
    REPORT_ACTIONS,
)

_TEXT_EXPLANATION = "Sent in your name when this is chosen. Empty sends the command itself."
_NO_DESCRIPTION = "Enter a description"


def read_command(current: str, taken: set[str], *, color: bool) -> str | None:
    # A new command for a menu item, or None when the owner went back.
    chosen: str | None = None

    def check(value: str) -> None:
        nonlocal chosen
        command = value.removeprefix("/")
        if not re.fullmatch(COMMAND_PATTERN, command):
            raise ValueError("Use up to 32 small letters, digits or underscores")
        if command != current and command in taken:
            raise ValueError("The menu already has this command")
        chosen = command

    read_name("Command", current, check, missing="Enter a command", color=color)
    return chosen


class MenuItemPage:
    # One item of the menu of a channel.

    def __init__(self, client: ChannelClient, *, color: bool) -> None:
        self.client = client
        self.color = color

    def add(self, channel: ChannelOverview) -> PageStep:
        command = read_command("", {item.command for item in channel.channel.menu}, color=self.color)
        if command is None:
            return PageStep()
        item_id = uuid4().hex
        added = False

        def save(description: str) -> None:
            nonlocal added
            change = MenuChange(id=item_id, add=True, command=command, description=description)
            self.client.change(channel.id, ChannelChange(menu=change))
            added = True

        read_name("Description", "", save, missing=_NO_DESCRIPTION, color=self.color)
        if not added:
            return PageStep()
        return PageStep(self.show(channel.id, item_id), selected=f"menu:{item_id}")

    def show(self, channel_id: str, item_id: str) -> str:
        # Return what the page before should say.
        selected = message = ""
        while True:
            channel = self.client.find(channel_id)
            if channel is None:
                return "This channel was deleted."
            item = next((item for item in channel.channel.menu if item.id == item_id), None)
            if item is None:
                return "This menu item was deleted."
            title = [Cell(channel.channel.name, role="channel"), Cell(" / menu")]
            groups = self._groups(channel, item)
            page = Page(View([Section(Cell(parts=title))], note=message), groups, color=self.color)
            action = page.choose(first=False, selected=selected)
            if action is None:
                return ""
            step = action() or PageStep()
            if step.left:
                return step.message
            selected, message = row_of(groups, action), step.message

    def _groups(self, channel: ChannelOverview, item: MenuItem) -> list[ActionGroup[PageStep]]:
        def row(key: str, label: str, value: Cell, run: Callable[[], PageStep] | None) -> Action[PageStep]:
            return Action(key, field(label), run, [value], enter="Change")

        reserved = item.command in REPORT_ACTIONS
        rows = [
            row("command", "Command", Cell(f"/{item.command}"), partial(self.rename, channel, item)),
            row("description", "Description", Cell(item.description), partial(self.describe, channel.id, item)),
            row("action", "Action", Cell(MENU_ACTIONS[item.action]), None if reserved else partial(self.choose_action, channel.id, item)),
        ]
        if item.action == "message":
            text = Cell(item.text) if item.text.strip() else Cell("empty", role="muted")
            rows.append(row("text", "Text", text, partial(self.edit_text, channel.id, item)))
        delete = Action("delete", Cell("Delete this menu item", role="danger"), partial(self.delete, channel, item), enter="Delete")
        return [ActionGroup(rows, "Menu item"), ActionGroup([delete], "Actions")]

    def rename(self, channel: ChannelOverview, item: MenuItem) -> PageStep:
        command = read_command(item.command, {other.command for other in channel.channel.menu}, color=self.color)
        if command is None or command == item.command:
            return PageStep()
        change = ChannelChange(menu=MenuChange(id=item.id, command=command))
        return PageStep(attempt(partial(self.client.change, channel.id, change)))

    def describe(self, channel_id: str, item: MenuItem) -> PageStep:
        def save(description: str) -> None:
            self.client.change(channel_id, ChannelChange(menu=MenuChange(id=item.id, description=description)))

        read_name("Description", item.description, save, missing=_NO_DESCRIPTION, color=self.color)
        return PageStep()

    def choose_action(self, channel_id: str, item: MenuItem) -> PageStep:
        options = {str(action): label for action, label in MENU_ACTIONS.items()}
        value = choose_option("Action", options, color=self.color, selected=item.action)
        if value is None or value == item.action:
            return PageStep()
        change = ChannelChange(menu=MenuChange.model_validate({"id": item.id, "action": value}))
        return PageStep(attempt(partial(self.client.change, channel_id, change)))

    def edit_text(self, channel_id: str, item: MenuItem) -> PageStep:
        def save(draft: str) -> None:
            self.client.change(channel_id, ChannelChange(menu=MenuChange(id=item.id, text=draft)))

        TextPage("Text", _TEXT_EXPLANATION, item.text, color=self.color).edit(save=save)
        return PageStep()

    def delete(self, channel: ChannelOverview, item: MenuItem) -> PageStep:
        facts = {"Menu item": Cell(f"/{item.command}"), "Channel": Cell(channel.channel.name, role="channel")}
        if not confirm_danger(DangerBox("Delete this menu item?", facts, "This cannot be undone.", "delete"), color=self.color):
            return PageStep()
        change = ChannelChange(menu=MenuChange(id=item.id, remove=True))
        message = attempt(partial(self.client.change, channel.id, change))
        return PageStep(message or "Deleted the menu item", left=not message)
