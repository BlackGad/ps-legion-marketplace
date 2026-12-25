from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from typing import Literal

from legion.cli._inbox_files import InboxFiles
from legion.reports._inbox_view import (
    columns,
    file_size,
    guardian_name,
    guardian_names,
    last_days,
    letter_cells,
    letter_view,
    more_letters,
    subject,
)
from legion.cli._page_helpers import choose_option
from legion.cli._status_commands import service_register_question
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
from legion.core._output import safe_text
from legion.host._post_client import PostClient
from legion.host._post_refusal import PostRefusalError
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
from legion.services.post._part import Part

type InboxMutation = Literal["give", "put_back", "delete"]


@dataclass(frozen=True)
class InboxResult:
    selected: str = ""
    message: str = ""
    changed: bool = False
    query: InboxRequest | None = None


class InboxPage:
    def __init__(self, client: PostClient, guardians: GuardianStore, files: InboxFiles, start: Callable[[], None], *, color: bool) -> None:
        self.client = client
        self.guardians = guardians
        self.files = files
        self.start = start
        self.color = color
        self.names: dict[str, str] = {}

    def show(self, query: InboxRequest | None = None) -> None:
        query = query or InboxRequest(action="list")
        selected = ""
        message = ""
        while True:
            self.names = guardian_names(self.guardians)
            try:
                data = self.client.inbox(InboxRequest(action=query.action), InboxListing)
            except PostError as error:
                if not self.service_problem(error):
                    return
                continue
            rows = data.letters
            if query.action == "finished":
                now = datetime.now(UTC)
                rows = [row for row in rows if finished_matches(row, query, now, data.keep_days)]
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
            label, *values = letter_cells(row, now, self.names)
            delete = Action("delete", Cell("Delete", role="danger"), partial(self.delete_row, row), key="x")
            actions.append(Action(row.letter_id, label, partial(self.open_row, row.letter_id), values, enter="Open", shortcuts=[delete]))
        groups = [ActionGroup(actions, heading, columns=columns(finished=finished), empty=empty, right_state=True)]
        if not finished and (more := more_letters(data.total - len(actions))):
            groups.append(ActionGroup([Action("more", Cell(more, role="side"), None)]))
        if finished:
            groups.insert(0, self.filters(query, data.letters, data.keep_days))
            count = len(data.letters)
            if count:
                side = Cell(f"{count} {'letter' if count == 1 else 'letters'}, {file_size(data.finished_bytes)}", role="side")
                groups.append(ActionGroup([Action("delete-finished", Cell("Delete all finished letters", role="danger"), partial(self.delete_finished, data), [side], enter="Delete")], "Actions"))
        elif query.action == "list":
            side = Cell(f"{data.other_count} more are waiting or in work" if data.other_count else "", role="side")
            groups.append(
                ActionGroup(
                    [
                        Action("all", Cell("Show all letters", role="side"), partial(self.open_list, "all"), [side], enter="Open"),
                        Action(
                            "finished",
                            Cell("Finished letters", role="hint"),
                            partial(self.open_list, "finished"),
                            [Cell(last_days(data.keep_days) if data.keep_days else "", role="side")],
                            enter="Open",
                        ),
                    ],
                )
            )
            if data.outgoing_count:
                count = Cell(f"{data.outgoing_count} waiting", role="side")
                delete = Action("delete-outgoing", Cell("Delete waiting messages", role="danger"), partial(self.delete_outgoing, data), [count], enter="Delete")
                groups.append(ActionGroup([delete], "Outgoing"))
        return Page(View([Section(title)], note=message), groups, color=self.color)

    def open_list(self, mode: str) -> InboxResult:
        self.show(InboxRequest(action="all" if mode == "all" else "finished"))
        return InboxResult(selected=mode)

    def filters(self, query: InboxRequest, rows: list[InboxRow], keep_days: int | None) -> ActionGroup[InboxResult]:
        guardians = sorted({name for row in rows for name in (row.destination.guardian, row.taken_guardian) if name})
        repositories = {str(row.destination.repository) for row in rows if row.destination.repository is not None}
        return ActionGroup(
            [
                self.filter_action(query, "days", str(query.days or ""), day_choices(keep_days)),
                self.filter_action(query, "guardian", query.guardian or "", {name: guardian_name(name, self.names) for name in guardians}),
                self.filter_action(query, "repository", str(query.repository or ""), {path: path for path in sorted(repositories)}),
            ],
            "Show",
        )

    def filter_action(self, query: InboxRequest, name: str, current: str, values: dict[str, str]) -> Action[InboxResult]:
        options = values if name == "days" else {"": "any"} | values
        label = name.title()
        return Action(name, Cell(label), partial(self.choose_filter, query, name, current, options), [Cell(safe_text(options.get(current, current)), role="side")], enter="Change")

    def choose_filter(self, query: InboxRequest, name: str, current: str, choices: dict[str, str]) -> InboxResult:
        value = choose_option(f"Show / {name.title()}", choices, color=self.color, selected=current)
        if value is not None:
            updated = query.model_dump()
            updated[name] = int(value) if name == "days" and value else value or None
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
            action = self.letter_page(letter, message=message).choose(first=False, selected=selected, scroll_view=True)
            if action is None:
                return InboxResult(selected=letter_id)
            result = action()
            if result is None:
                return InboxResult(selected=letter_id)
            if result.changed:
                return InboxResult(selected=result.selected, message=result.message, changed=True)
            selected, message = result.selected, result.message

    def letter_page(self, letter: InboxLetter, *, message: str = "", now: datetime | None = None) -> Page[InboxResult]:
        now = now or datetime.now(UTC)
        row = letter.row
        actions: list[Action[InboxResult]] = []
        if row.state != "done":
            actions.append(Action("give", Cell("Give it to a Guardian", role="hint"), partial(self.give, row), enter="Choose"))
        if row.state == "taken":
            actions.append(Action("put-back", Cell("Put it back", role="hint"), partial(self.change, row, "put_back"), enter="Put back"))
        for part in letter.manifest.parts:
            actions.append(Action(f"file:{part.part_id}", Cell(f"File: {safe_text(' '.join(part.display_name.split()))}", role="hint"), partial(self.file, row.letter_id, part), enter="Open or save"))
        for reply in letter.replies:
            actions.append(Action(f"reply:{reply.letter_id}", Cell(f"Reply: {subject(reply)}", role="hint"), partial(self.open_row, reply.letter_id), enter="Open"))
        actions.append(Action("delete", Cell("Delete this letter", role="danger"), partial(self.delete_row, row), enter="Delete"))
        return Page(letter_view(letter, now, self.names, message=message), [ActionGroup(actions, "Actions")], color=self.color)

    def give(self, row: InboxRow) -> InboxResult:
        names = {key: name for key, name in self.names.items() if key != row.destination.guardian}
        if not names:
            return InboxResult(message="There is no other Guardian to choose.")
        if guardian := choose_option("Give it to a Guardian", names, color=self.color):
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
        oldest = min(row.done_at for row in data.letters if row.done_at is not None)
        return self.apply(InboxRequest(action="delete_finished", oldest=oldest, read_at=data.read_at), "delete-finished")

    def delete_outgoing(self, data: InboxListing) -> InboxResult:
        box = DangerBox("Delete waiting messages?", {"Messages": str(data.outgoing_count)}, "A message the channel already picked up may still arrive.", "delete")
        if not confirm_danger(box, color=self.color):
            return InboxResult(selected="delete-outgoing")
        return self.apply(InboxRequest(action="delete_outgoing", read_at=data.read_at), "delete-outgoing")

    def change(self, row: InboxRow, action: InboxMutation, *, guardian: str | None = None) -> InboxResult:
        return self.apply(InboxRequest(action=action, selection=selection(row), guardian=guardian), row.letter_id)

    def apply(self, query: InboxRequest, selected: str) -> InboxResult:
        try:
            change = self.client.inbox(query, InboxChanged)
        except PostError as error:
            return InboxResult(selected=selected, message=str(error))
        if change.changed:
            message = {
                "give": f"Given to {guardian_name(query.guardian, self.names)}",
                "put_back": "Put back",
                "delete": "Deleted",
                "delete_finished": "Deleted the finished letters",
                "delete_outgoing": "Deleted the waiting messages",
            }[query.action]
        elif query.action == "delete_finished":
            message = "There are no finished letters left to delete."
        elif query.action == "delete_outgoing":
            message = "There are no waiting messages left to delete."
        elif change.reason:
            message = change.reason
        elif (current := change.current) is None:
            message = "This letter is already deleted."
        elif current.state == "taken":
            message = f"{guardian_name(current.taken_guardian, self.names)} has taken this letter. Nothing was changed."
        elif current.state == "done":
            message = "This letter is finished. Nothing was changed."
        elif current.destination.guardian:
            message = f"This letter is waiting for {guardian_name(current.destination.guardian, self.names)}. Nothing was changed."
        else:
            message = "This letter is waiting again. Nothing was changed."
        if change.changed and query.action in ("delete", "delete_finished"):
            selected = ""
        return InboxResult(selected=selected, changed=change.changed, message=message)

    def file(self, letter_id: str, part: Part) -> InboxResult:
        selected = f"file:{part.part_id}"
        choice = choose_option(safe_text(" ".join(part.display_name.split())), {"save": "Save file", "open": "Open file"}, color=self.color)
        try:
            if choice == "open":
                message = self.files.open(letter_id, part)
            elif choice == "save":
                message = self.files.save(letter_id, part)
            else:
                message = ""
        except PostError as error:
            message = str(error)
        except (OSError, ValueError):
            message = "Post could not open or save the file."
        return InboxResult(selected=selected, message=message)

    def service_problem(self, error: PostError) -> bool:
        groups = []
        if error.code == "unavailable" and not isinstance(error, PostRefusalError):
            groups.append(ActionGroup([Action("start", Cell("Start the Legion service", role="hint"), self.confirm_start, enter="Start")]))
        view = View([Section("Inbox"), Lines([str(error)])])
        action = Page(view, groups, color=self.color).choose(first=False)
        if action is None:
            return False
        action()
        return True

    def confirm_start(self) -> None:
        view = View([Section("Inbox"), Lines([service_register_question()])])
        if Page(view, color=self.color).read(prompt="Type yes to register:") == "yes":
            self.start()


# The whole kept time first, then shorter ones: each day of a short time, a few useful ones of a long time.
def day_choices(keep_days: int | None) -> dict[str, str]:
    shorter = range(1, max(keep_days, 2)) if keep_days is not None and keep_days <= 7 else [days for days in (1, 3, 7, 30) if keep_days is None or days < keep_days]
    whole = "all" if keep_days is None else last_days(keep_days)
    return {"": whole} | {str(days): "today" if days == 1 else last_days(days) for days in shorter}


def selection(row: InboxRow) -> InboxSelection:
    return InboxSelection(letter_id=row.letter_id, revision=row.revision)
