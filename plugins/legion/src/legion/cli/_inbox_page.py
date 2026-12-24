from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from tempfile import mkdtemp
from typing import Literal

import click

from legion.cli._inbox_view import (
    columns,
    file_size,
    letter_cells,
    letter_view,
    long_letter,
    safe_text,
    subject,
)
from legion.console import (
    Action,
    Cell,
    DangerBox,
    Lines,
    Section,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page, confirm_danger
from legion.host._post_client import PostClient
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.post import PostError
from legion.services.post._inbox import finished_matches
from legion.services.post._inbox_models import (
    InboxChanged,
    InboxLetter,
    InboxListing,
    InboxRequest,
    InboxRow,
    InboxSelection,
)

type InboxMutation = Literal["give", "put_back", "delete"]


@dataclass(frozen=True)
class InboxResult:
    selected: str = ""
    message: str = ""
    changed: bool = False
    query: InboxRequest | None = None


class InboxPage:
    def __init__(self, client: PostClient, guardians: GuardianStore, start: Callable[[], None], *, color: bool) -> None:
        self.client = client
        self.guardians = guardians
        self.start = start
        self.color = color

    def show(self, query: InboxRequest | None = None) -> None:
        query = query or InboxRequest(action="list")
        selected = ""
        message = ""
        while True:
            try:
                data = self.client.inbox(InboxRequest(action=query.action), InboxListing)
            except PostError as error:
                if not self.service_problem(error):
                    return
                continue
            rows = data.letters
            if query.action == "finished":
                now = datetime.now(UTC)
                rows = [row for row in rows if finished_matches(row, query, now)]
            page = self.list_page(query, data, rows, message=message)
            if not selected and query.action == "finished" and rows:
                selected = rows[0].letter_id
            action = page.choose(first=False, selected=selected)
            if action is None:
                return
            result = action() or InboxResult()
            query = result.query or query
            selected, message = result.selected, result.message

    def list_page(self, query: InboxRequest, data: InboxListing, rows: list[InboxRow], *, message: str = "", now: datetime | None = None) -> Page[InboxResult]:
        now = now or datetime.now(UTC)
        finished = query.action == "finished"
        title = {"list": "Inbox", "all": "Inbox / All letters", "finished": "Inbox / Finished letters"}[query.action]
        heading = {"list": "Needs you", "all": "New and taken", "finished": "Finished"}[query.action]
        empty = {"list": "No letters need you.", "all": "No new or taken letters.", "finished": "No finished letters match."}[query.action]
        actions = []
        for row in rows:
            label, *values = letter_cells(row, now)
            delete = Action("delete", Cell("Delete", role="danger"), partial(self.delete_row, row), key="x")
            actions.append(Action(row.letter_id, label, partial(self.open_row, row.letter_id), values, enter="Open", shortcuts=[delete]))
        groups = [ActionGroup(actions, heading, columns=columns(finished=finished), empty=empty, stack_when_narrow=True)]
        if finished:
            groups.insert(0, self.filters(query, data.letters))
            count = len(data.letters)
            if count:
                side = Cell(f"{count} {'letter' if count == 1 else 'letters'}, {file_size(data.finished_bytes)}", role="side")
                groups.append(
                    ActionGroup(
                        [Action("delete-finished", Cell("Delete all finished letters", role="danger"), partial(self.delete_finished, data), [side], enter="Delete")], "Actions", stack_when_narrow=True
                    )
                )
        elif query.action == "list":
            side = Cell(f"{data.other_count} more are waiting or in work" if data.other_count else "", role="side")
            groups.append(
                ActionGroup(
                    [
                        Action("all", Cell("Show all letters", role="hint"), partial(self.open_list, "all"), [side], enter="Open"),
                        Action("finished", Cell("Finished letters", role="hint"), partial(self.open_list, "finished"), [Cell("last 3 days", role="side")], enter="Open"),
                    ],
                    stack_when_narrow=True,
                )
            )
        return Page(View([Section(title)], note=message), groups, color=self.color)

    def open_list(self, mode: str) -> InboxResult:
        self.show(InboxRequest(action="all" if mode == "all" else "finished"))
        return InboxResult(selected=mode)

    def filters(self, query: InboxRequest, rows: list[InboxRow]) -> ActionGroup[InboxResult]:
        guardians = sorted({name for row in rows for name in (row.destination.guardian, row.taken_guardian) if name})
        repositories = {str(row.destination.repository) for row in rows if row.destination.repository is not None}
        return ActionGroup(
            [
                self.filter_action(query, "days", str(query.days), {"1": "today", "2": "last 2 days", "3": "last 3 days"}),
                self.filter_action(query, "guardian", query.guardian or "", {name: name for name in guardians}),
                self.filter_action(query, "repository", str(query.repository or ""), {path: path for path in sorted(repositories)}),
            ],
            "Show",
            stack_when_narrow=True,
        )

    def filter_action(self, query: InboxRequest, name: str, current: str, values: dict[str, str]) -> Action[InboxResult]:
        options = values if name == "days" else {"": "any"} | values
        label = name.title()
        return Action(name, Cell(label), partial(self.choose_filter, query, name, current, options), [Cell(safe_text(options.get(current, current)), role="side")], enter="Change")

    def choose_filter(self, query: InboxRequest, name: str, current: str, choices: dict[str, str]) -> InboxResult:
        value = self.choose(f"Show / {name.title()}", choices, selected=current)
        if value is not None:
            updated = query.model_dump()
            updated[name] = int(value) if name == "days" else value or None
            # Keep the filter on the current Finished page.
            return InboxResult(selected=name, query=InboxRequest.model_validate(updated))
        return InboxResult(selected=name)

    def open_row(self, letter_id: str) -> InboxResult:
        message = ""
        selected = ""
        while True:
            try:
                letter = self.client.inbox(InboxRequest(action="open", letter_id=letter_id), InboxLetter)
            except PostError as error:
                return InboxResult(selected=letter_id, message=message or str(error))
            action = self.letter_page(letter, message=message).choose(first=False, selected=selected)
            if action is None:
                return InboxResult(selected=letter_id)
            result = action()
            if result is None:
                return InboxResult(selected=letter_id)
            if result.changed:
                return InboxResult(selected=letter_id)
            selected, message = result.selected, result.message

    def letter_page(self, letter: InboxLetter, *, message: str = "", now: datetime | None = None) -> Page[InboxResult]:
        now = now or datetime.now(UTC)
        row = letter.row
        actions: list[Action[InboxResult]] = []
        excerpt = long_letter(letter)
        if excerpt:
            actions.append(Action("text", Cell("Read full letter", role="hint"), partial(self.full_letter, letter, now), enter="Read"))
        if row.state != "done":
            actions.append(Action("give", Cell("Give it to a Guardian", role="hint"), partial(self.give, row), enter="Choose"))
        if row.state == "taken":
            actions.append(Action("put-back", Cell("Put it back", role="hint"), partial(self.change, row, "put_back"), enter="Put back"))
        actions.append(Action("delete", Cell("Delete this letter", role="danger"), partial(self.delete_row, row), enter="Delete"))
        for part in letter.manifest.parts:
            actions.append(
                Action(f"file:{part.part_id}", Cell(f"File: {safe_text(part.display_name)}", role="hint"), partial(self.file, letter, part.part_id, part.display_name), enter="Open or save")
            )
        for reply in letter.replies:
            actions.append(Action(f"reply:{reply.letter_id}", Cell(f"Reply: {subject(reply)}", role="hint"), partial(self.open_row, reply.letter_id), enter="Open"))
        return Page(letter_view(letter, now, message=message, excerpt=excerpt), [ActionGroup(actions, "Actions")], color=self.color)

    def full_letter(self, letter: InboxLetter, now: datetime) -> InboxResult:
        view = letter_view(letter, now)
        Page(View([Section(f"Inbox / {subject(letter.row)}")]), color=self.color).show(lambda: View(view.pieces[1:]))
        return InboxResult(selected="text")

    def give(self, row: InboxRow) -> InboxResult:
        try:
            guardians = self.guardians.list_guardians().guardians
        except OSError:
            return InboxResult(message="Guardians could not be read.")
        names = {key: record.name for key, record in sorted(guardians.items()) if record is not None and key != row.destination.guardian}
        if not names:
            return InboxResult(message="There is no other Guardian to choose.")
        if guardian := self.choose("Give it to a Guardian", names):
            return self.change(row, "give", guardian=guardian)
        return InboxResult()

    def delete_row(self, row: InboxRow) -> InboxResult:
        box = DangerBox("Delete this letter?", {"Letter": subject(row)}, "This cannot be undone.", "delete")
        if confirm_danger(box, color=self.color):
            return self.change(row, "delete")
        return InboxResult(selected=row.letter_id)

    def delete_finished(self, data: InboxListing) -> InboxResult:
        box = DangerBox("Delete all finished letters?", {"Letters": str(len(data.letters)), "Size": file_size(data.finished_bytes)}, "This also deletes letters hidden by the filters.", "delete")
        if not confirm_danger(box, color=self.color):
            return InboxResult(selected="delete-finished")
        return self.apply(InboxRequest(action="delete_finished", finished=[selection(row) for row in data.letters]), "delete-finished")

    def change(self, row: InboxRow, action: InboxMutation, *, guardian: str | None = None) -> InboxResult:
        return self.apply(InboxRequest(action=action, selection=selection(row), guardian=guardian), row.letter_id)

    def apply(self, query: InboxRequest, selected: str) -> InboxResult:
        try:
            changed = self.client.inbox(query, InboxChanged).changed
        except PostError as error:
            return InboxResult(selected=selected, message=str(error))
        return InboxResult(selected=selected, changed=changed, message="" if changed else "The Inbox changed. Review it before trying again.")

    def choose(self, title: str, options: dict[str, str], *, selected: str = "") -> str | None:
        actions = [Action(f"option:{key}", Cell(safe_text(label), role="hint"), partial(str, key), enter="Choose") for key, label in options.items()]
        choice = Page(View([Section(title)]), [ActionGroup(actions)], color=self.color).choose(first=False, selected=f"option:{selected}")
        return choice() if choice is not None else None

    def file(self, letter: InboxLetter, part_id: str, name: str) -> InboxResult:
        selected = f"file:{part_id}"
        choice = self.choose(safe_text(name), {"save": "Save file", "open": "Open file"})
        try:
            if choice == "open":
                # Give the local application a path built entirely by Legion.
                suffix = Path(name).suffix
                suffix = suffix if suffix.removeprefix(".").isascii() and suffix.removeprefix(".").isalnum() else ""
                directory = Path(mkdtemp(prefix="legion-letter-"))
                target = directory / f"attachment{suffix}"
            elif choice == "save":
                path = Page(View([Section("Save file")]), color=self.color).read(safe_text(Path(name).name), prefill=True, prompt="Save to")
                if not path:
                    return InboxResult(selected=selected)
                target = Path(path).expanduser().absolute()
                if target.exists() or target.is_symlink():
                    box = DangerBox("Replace this file?", {"File": safe_text(str(target))}, "This cannot be undone.", "replace")
                    if not confirm_danger(box, color=self.color):
                        return InboxResult(selected=selected)
            else:
                return InboxResult(selected=selected)
            self.client.inbox_save(selection(letter.row), part_id, target)
            if choice == "open":
                if click.launch(str(target)):
                    return InboxResult(selected=selected, message="The file could not be opened.")
                return InboxResult(selected=selected)
            return InboxResult(selected=selected, message=f"Saved {safe_text(str(target))}")
        except PostError as error:
            return InboxResult(selected=selected, message=str(error))
        except (OSError, ValueError):
            return InboxResult(selected=selected, message="Post could not open or save the file.")

    def service_problem(self, error: PostError) -> bool:
        groups = []
        if error.code == "unavailable":
            groups.append(ActionGroup([Action("start", Cell("Start the Legion service", role="hint"), self.start, enter="Start")]))
        view = View([Section("Inbox"), Lines([str(error)])])
        action = Page(view, groups, color=self.color).choose(first=False)
        if action is None:
            return False
        action()
        return True


def selection(row: InboxRow) -> InboxSelection:
    return InboxSelection(letter_id=row.letter_id, revision=row.revision)
