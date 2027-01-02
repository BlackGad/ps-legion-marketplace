from datetime import UTC, datetime

from legion.console import (
    Cell,
    Facts,
    Lines,
    ListPiece,
    Section,
    View,
)
from legion.core._text import safe_text
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.post.letters import (
    InboxChanged,
    InboxLetter,
    InboxListing,
    InboxRow,
    Mailbox,
)
from legion.services.sessions._session import activity_text


def subject(row: InboxRow) -> str:
    return safe_text(row.first_line) or "(no first line)"


def guardian_names(guardians: GuardianStore) -> dict[str, str]:
    try:
        return {key: record.name for key, record in guardians.list_guardians().guardians.items() if record is not None}
    except OSError:
        return {}


def guardian_name(guardian: str | None, names: dict[str, str]) -> str:
    return safe_text(names.get(guardian, guardian.replace("-", " ").title())) if guardian else ""


def change_message(action: str, guardian: str | None, change: InboxChanged, names: dict[str, str]) -> str:
    if change.changed:
        return {
            "give": f"Given to {guardian_name(guardian, names)}",
            "put_back": "Put back",
            "delete": "Deleted",
            "delete_finished": "Deleted the finished letters",
            "delete_outgoing": "Deleted the waiting messages",
        }[action]
    if action == "delete_finished":
        return "There are no finished letters left to delete."
    if action == "delete_outgoing":
        return "There are no waiting messages left to delete."
    if change.reason:
        return change.reason
    current = change.current
    if current is None:
        return "This letter is already deleted."
    if current.state == "taken":
        return f"{guardian_name(current.taken_guardian, names)} has taken this letter. Nothing was changed."
    if current.state == "done":
        return "This letter is finished. Nothing was changed."
    if current.destination.guardian:
        return f"This letter is waiting for {guardian_name(current.destination.guardian, names)}. Nothing was changed."
    return "This letter is waiting again. Nothing was changed."


def address(mailbox: Mailbox, names: dict[str, str], *, full: bool = False) -> Cell:
    parts = []
    if mailbox.guardian:
        parts.append(Cell(guardian_name(mailbox.guardian, names), role="guardian"))
    if mailbox.repository:
        if parts:
            parts.append(Cell(" · "))
        parts.append(Cell(safe_text(mailbox.repository.name), role="id"))
        if full:
            parts.append(Cell("  " + safe_text(str(mailbox.repository)), role="muted"))
    return Cell(parts=parts) if parts else Cell("nobody yet", role="low")


def sender(row: InboxRow, names: dict[str, str]) -> Cell:
    if row.source:
        return address(row.source, names)
    display = row.topic_name or row.source_name or ""
    if row.source_name and row.topic_name and not f"{row.topic_name}, ".startswith(f"{row.source_name}, "):
        display = f"{row.source_name} · {row.topic_name}"
    return Cell(safe_text(display))


def reason(row: InboxRow, names: dict[str, str]) -> str:
    if row.attention is not None:
        guardian = row.taken_guardian if row.attention.kind == "taken" else row.destination.guardian if row.attention.kind == "deleted" else None
        if guardian:
            return row.attention.text(guardian_name(guardian, names))
    return safe_text(row.reason)


def columns(*, finished: bool) -> list[str]:
    return ["From", "For", "Letter", "Finished" if finished else "Age"]


def letter_cells(row: InboxRow, now: datetime, names: dict[str, str]) -> list[Cell]:
    at = datetime.fromtimestamp(row.saved_at, UTC)
    detail = Cell(reason(row, names), role="low")
    age = activity_text(at, now).removeprefix("active ").removesuffix(" ago")
    if age == "yesterday":
        age = "1 day"
    holder = guardian_name(row.taken_guardian, names)
    if row.done_at is not None:
        age = activity_text(datetime.fromtimestamp(row.done_at, UTC), now, clock=True)
        note = f": {safe_text(row.note)}" if row.note else ""
        detail = Cell(holder + note, role="muted")
    elif row.state == "taken" and not row.reason:
        detail = Cell(f"Taken by {holder}", role="muted")
    letter = Cell(subject(row), below=[detail] if detail.text else [], word_limit=True)
    return [sender(row, names), address(row.destination, names), letter, Cell(age, role="muted")]


def inbox_view(data: InboxListing, now: datetime, names: dict[str, str]) -> View:
    notes = [more_letters(data.total - len(data.letters))]
    if data.other_count:
        notes.append(f"{data.other_count} more are waiting or in work")
    rows = [letter_cells(row, now, names) for row in data.letters]
    return View(
        [Section("Inbox"), Section("Needs you"), ListPiece(columns(finished=False), rows, empty="No letters need you.", right_state=True), Lines([Cell(note, role="side") for note in notes if note])]
    )


def more_letters(count: int) -> str:
    return f"{count} more" if count > 0 else ""


def count_text(count: int) -> str:
    return f"{count} letter needs you" if count == 1 else f"{count} letters need you"


def days_count(days: int) -> str:
    return f"{days} day" if days == 1 else f"{days} days"


# The time that finished letters can be chosen or kept, in the words of the pages.
def last_days(days: int) -> str:
    return "last day" if days == 1 else f"last {days} days"


def file_size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    unit = "KB"
    amount = size / 1024
    for larger in ("MB", "GB", "TB"):
        if amount < 1024:
            break
        amount /= 1024
        unit = larger
    return f"{amount:.3g} {unit}"


def letter_view(letter: InboxLetter, now: datetime, names: dict[str, str], *, message: str = "") -> View:
    row = letter.row
    facts: dict[str, str | Cell] = {"From": sender(row, names), "For": address(row.destination, names, full=True)}
    if letter.what_comes_in:
        facts["What comes in"] = safe_text(letter.what_comes_in)
    facts["Arrived"] = activity_text(datetime.fromtimestamp(row.saved_at, UTC), now, clock=True)
    if parts := letter.manifest.parts:
        facts["Files"] = f"{len(parts)} {'file' if len(parts) == 1 else 'files'}, {file_size(sum(part.size for part in parts))}"
    if row.reason:
        facts["Needs you"] = Cell(reason(row, names), role="low")
    holder = guardian_name(row.taken_guardian, names)
    if row.taken_at is not None:
        facts["Taken"] = f"{holder} · {activity_text(datetime.fromtimestamp(row.taken_at, UTC), now, clock=True)}"
    if row.done_at is not None:
        facts["Finished"] = f"{holder} · {activity_text(datetime.fromtimestamp(row.done_at, UTC), now, clock=True)}"
    if row.note:
        facts["Note"] = safe_text(row.note)
    text = letter.manifest.text.replace("\r\n", "\n")
    return View(
        [
            Section(f"Inbox / {subject(row)}"),
            Lines([Cell(message, role="muted")] if message else []),
            Section("Letter"),
            Facts(facts, indent="  "),
            Lines(["", *(safe_text(line) for line in text.split("\n"))]),
        ],
    )
