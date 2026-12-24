from collections.abc import Callable
from functools import partial
from pathlib import Path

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
from legion.core._atomic_write import FileChangedError
from legion.core._guardian import DUTY_LIMIT, Guardian, validate_name
from legion.core._guardian_row import GuardianRow
from legion.core._guardian_store import (
    change_guardian,
    read_guardian,
    read_guardian_text,
    save_guardian_text,
)
from legion.core._guardian_text import GuardianText, GuardianTextField
from legion.core._settings_io import SettingsError
from legion.services.channels._guardian_delete import delete_guardian, guardian_channel_links

TEXT_CHANGED = "Your draft is still here and Save will replace the newer text."
TEXT_FIELDS: dict[GuardianTextField, str] = {
    "profile.md": "Character",
    "notes.md": "Notes",
}


def _preview(text: str) -> Cell:
    lines = text.splitlines()
    below = [Cell(line) for line in lines[1:3]]
    if len(lines) > 3:
        more = len(lines) - 3
        below.append(Cell(f"{more} more {'line' if more == 1 else 'lines'}", mark="more", role="muted"))
    return Cell(lines[0] if lines else "Empty", role=None if lines else "muted", below=below)


class GuardianPage:
    def __init__(self, home: Path, *, color: bool) -> None:
        self.home = home
        self.color = color

    def show(self, row: GuardianRow) -> bool:
        selected = ""
        message = ""

        def apply(key: str, run: Callable[[], str | None]) -> None:
            nonlocal selected, message
            selected = key
            try:
                selected = run() or key
            except (OSError, SettingsError, ValueError) as error:
                message = str(error)

        while selected != "deleted":
            problem = ""
            try:
                guardian = read_guardian(self.home, row.id)
                if guardian is None:
                    problem = f"{row.id}/guardian.json is missing."
            except (OSError, ValueError) as error:
                guardian = None
                problem = str(error)
            name = guardian.name if guardian else row.name or row.id
            fields: list[Action[None]] = []
            duties: list[Action[None]] = []
            if guardian is not None:
                fields.append(Action("name", Cell("Name", role="column"), partial(apply, "name", partial(self.rename, guardian)), [Cell(name, role="guardian")], enter="Change"))
            for field, label in TEXT_FIELDS.items():
                try:
                    source = read_guardian_text(self.home, row.id, field)
                except (OSError, ValueError) as error:
                    problem = problem or (row.problem["problem"] if row.problem else str(error))
                else:
                    edit = partial(self._edit_text, row.id, name, field, source)
                    fields.append(Action(field, Cell(label, role="column"), partial(apply, field, edit), [_preview(source.text)], enter="Change"))
            if guardian is not None:
                duties = self._duties(guardian, apply)

            def delete_current(name: str = name) -> str | None:
                return "deleted" if self.delete(row.id, name) else None

            groups = [ActionGroup(fields, "Guardian"), ActionGroup(duties, "Duties", empty="Duties are unavailable.")]
            if guardian is not None:
                add = partial(apply, "add", partial(self._edit_duty, guardian, None))
                groups.append(ActionGroup([Action("add", Cell(" Add a duty", role="add", mark="add"), add, enter="Add")]))
            groups.append(ActionGroup([Action("delete", Cell("Delete this Guardian", role="danger"), partial(apply, "delete", delete_current), enter="Delete")], "Actions"))
            note = message or problem
            if not note and guardian is not None and len(guardian.duties) == 1:
                note = "A Guardian needs at least one duty."
            view = View([Section(Cell(name, role="guardian"))], note=Cell(note, role="danger" if message or problem else "muted") if note else "")
            action = Page(view, groups, color=self.color).choose(first=False, selected=selected)
            if action is None:
                return False
            message = ""
            action()
        return True

    def rename(self, guardian: Guardian) -> None:
        view = View([Section("Rename Guardian")])
        name = Page(view, color=self.color).read(guardian.name, prefill=True, validate=validate_name)
        if name is not None:
            change_guardian(self.home, guardian, name=name)

    def delete(self, identifier: str, name: str) -> bool:
        links = guardian_channel_links(self.home, identifier)
        box = DangerBox(
            "Delete this Guardian?",
            {"Guardian": Cell(name, role="guardian")},
            "This cannot be undone.",
            "delete",
            more_label="Will also be deleted",
            more_facts={"Links": Cell(links[0], role="channel", below=[Cell(link, role="channel") for link in links[1:]])} if links else None,
        )
        if not confirm_danger(box, color=self.color):
            return False
        delete_guardian(self.home, identifier)
        return True

    def _edit_text(self, guardian: str, name: str, field: GuardianTextField, source: GuardianText) -> None:
        def save(draft: str) -> str | None:
            nonlocal source
            try:
                save_guardian_text(self.home, guardian, field, draft, tag=source.tag)
            except FileChangedError:
                source = read_guardian_text(self.home, guardian, field)
                return TEXT_CHANGED
            return None

        explanation = "How this Guardian speaks and behaves, in your own words." if field == "profile.md" else "What this Guardian should remember across repositories."
        TextPage(f"{name} · {TEXT_FIELDS[field]}", explanation, source.text, color=self.color).edit(save=save)

    def _duties(self, guardian: Guardian, apply: Callable[[str, Callable[[], str | None]], None]) -> list[Action[None]]:
        rows = []
        for index, duty in enumerate(guardian.duties):
            key = f"duty-{index}"
            edit = partial(apply, key, partial(self._edit_duty, guardian, index))
            shortcuts = [Action("rename", Cell("Rename", role="hint"), edit, key="r")]
            if len(guardian.duties) > 1:
                delete = partial(apply, key, partial(self._delete_duty, guardian, index))
                shortcuts.append(Action("delete", Cell("Delete", role="danger"), delete, key="x"))
            label = Cell(parts=[Cell(" ", mark="bullet", role="muted"), Cell(duty)], hanging_indent=2)
            rows.append(Action(key, label, edit, enter="Change", shortcuts=shortcuts))
        return rows

    def _edit_duty(self, guardian: Guardian, index: int | None) -> str | None:
        original = guardian.duties[index] if index is not None else ""

        def save(draft: str) -> str | None:
            nonlocal guardian, index
            duties = list(guardian.duties)
            if index is None:
                duties.append(draft)
            else:
                duties[index] = draft
            try:
                change_guardian(self.home, guardian, duties=duties)
            except FileChangedError:
                current = read_guardian(self.home, guardian.id)
                if current is None:
                    raise ValueError(f"Guardian {guardian.id} is unavailable.") from None
                if index is not None:
                    duty = guardian.duties[index]
                    if current.duties.count(duty) == 1:
                        index = current.duties.index(duty)
                    elif len(current.duties) != len(guardian.duties):
                        index = None
                guardian = current
                return TEXT_CHANGED if index is not None else "Your draft is still here and Save will add it to the current duties."
            return None

        page = TextPage(f"{guardian.name} · Duty", "What this Guardian does.", original, limit=DUTY_LIMIT, color=self.color)
        if page.edit(save=save) is not None:
            return f"duty-{index if index is not None else len(guardian.duties)}"
        return None

    def _delete_duty(self, guardian: Guardian, index: int) -> str | None:
        box = DangerBox("Delete this duty?", {"Duty": guardian.duties[index]}, "This cannot be undone.", "delete")
        if not confirm_danger(box, color=self.color):
            return None
        duties = list(guardian.duties)
        del duties[index]
        change_guardian(self.home, guardian, duties=duties)
        return f"duty-{min(index, len(duties) - 1)}"
