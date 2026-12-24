from collections.abc import Callable
from dataclasses import replace
from functools import partial
from pathlib import Path

from legion.cli._duty_editor import TEXT_CHANGED, DutyEditor
from legion.cli._page_actions import PageActions
from legion.console import (
    Action,
    Cell,
    DangerBox,
    Piece,
    Problem,
    Section,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page, confirm_danger
from legion.console._text_page import TextPage
from legion.core._atomic_write import FileChangedError
from legion.services.channels import _channel
from legion.services.guardians._guardian import validate_name
from legion.services.guardians._guardian_store import GuardianDetails, GuardianStore
from legion.services.guardians._guardian_text import GuardianTextField
from legion.services.sessions._session_store import SessionStore

TEXT_FIELDS: dict[GuardianTextField, str] = {
    "profile.md": "Character",
    "notes.md": "Notes",
}


def _preview(text: str, *, skip_headings: bool = False) -> Cell:
    lines = text.splitlines()
    if skip_headings:
        lines = [line for line in lines if line.strip() and not line.lstrip().startswith("#")]
    below = [Cell(line) for line in lines[1:3]]
    if len(lines) > 3:
        more = len(lines) - 3
        below.append(Cell(f"{more} more {'line' if more == 1 else 'lines'}", mark="more", role="muted"))
    return Cell(lines[0] if lines else "Empty", role=None if lines else "muted", below=below)


class GuardianPage:
    def __init__(self, home: Path, *, color: bool, guardian_store: GuardianStore, session_store: SessionStore) -> None:
        self.guardian_store = guardian_store
        self.session_store = session_store
        self.home = home
        self.color = color

    def show(self, guardian: str) -> bool:
        actions = PageActions()
        duty_editor = DutyEditor(self.home, guardian, color=self.color, guardian_store=self.guardian_store)
        deleted = False

        def delete_current(name: str) -> None:
            nonlocal deleted
            deleted = self.delete(guardian, name)

        while not deleted:
            details = self.guardian_store.read_guardian_details(guardian)
            name = details.guardian.name if details.guardian else guardian
            groups = [
                self._fields(guardian, name, details, actions),
                self._duties(details, duty_editor, actions),
                self._actions(partial(delete_current, name), actions),
            ]
            action = Page(self._view(name, details, actions.message), groups, color=self.color).choose(first=False, selected=actions.selected)
            if action is None:
                return False
            action()
        return True

    @staticmethod
    def _view(name: str, details: GuardianDetails, message: str) -> View:
        pieces: list[Piece] = [Section(Cell(name, role="guardian"))]
        if details.problem is not None:
            problem = details.problem
            pieces.append(Problem(problem["problem"].rstrip(".") + ".", problem["fix"].rstrip(".") + "."))
        note = Cell(message, role="danger") if message else Cell()
        if not message and details.guardian and len(details.guardian.duties) == 1:
            note = Cell("A Guardian needs at least one duty.", role="muted")
        return View(pieces, note=note if note.text else "")

    def _fields(self, guardian: str, name: str, details: GuardianDetails, actions: PageActions) -> ActionGroup[None]:
        fields = []
        if details.guardian is not None:
            rename = partial(actions.run, "name", partial(self.rename, guardian))
            fields.append(Action("name", Cell("Name", role="column"), rename, [Cell(name, role="guardian")], enter="Change"))
        for field, label in TEXT_FIELDS.items():
            if field in details.texts:
                edit = partial(actions.run, field, partial(self._edit_text, guardian, name, field))
                preview = _preview(details.texts[field], skip_headings=field == "profile.md")
                fields.append(Action(field, Cell(label, role="column"), edit, [preview], enter="Change"))
        return ActionGroup(fields, "Guardian")

    @staticmethod
    def _duties(details: GuardianDetails, editor: DutyEditor, actions: PageActions) -> ActionGroup[None]:
        if details.guardian is None:
            return ActionGroup([], "Duties", empty="Duties are unavailable.")
        duties = details.guardian.duties
        rows = []
        for index, duty in enumerate(duties):
            key = f"duty-{index}"
            edit = partial(actions.run, key, partial(editor.edit, duties, index))
            shortcuts = [Action("rename", Cell("Rename", role="hint"), edit, key="r")]
            if len(duties) > 1:
                delete = partial(actions.run, key, partial(editor.delete, duty, index))
                shortcuts.append(Action("delete", Cell("Delete", role="danger"), delete, key="x"))
            rows.append(Action(key, Cell(duty, mark="bullet"), edit, enter="Change", shortcuts=shortcuts))
        add = partial(actions.run, "add", partial(editor.edit, duties))
        rows.append(Action("add", Cell("Add a duty", role="add", mark="add"), add, enter="Add"))
        return ActionGroup(rows, "Duties")

    @staticmethod
    def _actions(delete: Callable[[], None], actions: PageActions) -> ActionGroup[None]:
        return ActionGroup(
            [Action("delete", Cell("Delete this Guardian", role="danger"), partial(actions.run, "delete", delete), enter="Delete")],
            "Actions",
        )

    def rename(self, guardian: str) -> None:
        current = self.guardian_store.read_guardian(guardian)
        if current is None:
            raise ValueError(f"{guardian}/guardian.json is missing.")
        view = View([Section("Rename Guardian")])
        name = Page(view, color=self.color).read(current.name, prefill=True, validate=validate_name)
        if name is not None:
            self.guardian_store.edit_guardian(guardian, lambda record: replace(record, name=name))

    def delete(self, identifier: str, name: str) -> bool:
        links = self.guardian_store.guardian_channel_links(identifier)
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
        remove_channel = partial(_channel.remove, self.home, guardian=identifier, session_store=self.session_store)
        self.guardian_store.delete_guardian(identifier, self.session_store, remove_channel=remove_channel)
        return True

    def _edit_text(self, guardian: str, name: str, field: GuardianTextField) -> None:
        source = self.guardian_store.read_guardian_text(guardian, field)

        def save(draft: str) -> None:
            nonlocal source
            try:
                self.guardian_store.save_guardian_text(guardian, field, draft, tag=source.tag)
            except FileChangedError:
                source = self.guardian_store.read_guardian_text(guardian, field)
                raise ValueError(TEXT_CHANGED) from None

        explanation = "How this Guardian speaks and behaves, in your own words." if field == "profile.md" else "What this Guardian should remember across repositories."
        TextPage(f"{name} · {TEXT_FIELDS[field]}", explanation, source.text, color=self.color).edit(save=save)
