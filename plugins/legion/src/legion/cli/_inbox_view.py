from datetime import UTC, datetime
from unicodedata import category

from legion.console import (
    Cell,
    Facts,
    Lines,
    ListPiece,
    Section,
    View,
)
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.post._inbox_models import InboxLetter, InboxListing, InboxRow
from legion.services.post._mailbox import Mailbox
from legion.services.sessions._session import activity_text


def safe_text(text: str) -> str:
    return "".join(" " if char == "\t" or category(char) == "Zs" else char if char.isprintable() or char == "\u200d" else char.encode("unicode_escape").decode("ascii") for char in text)


def subject(row: InboxRow) -> str:
    return safe_text(row.first_line) or "(no first line)"


def guardian_names(guardians: GuardianStore) -> dict[str, str]:
    try:
        return {key: record.name for key, record in guardians.list_guardians().guardians.items() if record is not None}
    except OSError:
        return {}


def guardian_name(guardian: str | None, names: dict[str, str]) -> str:
    return safe_text(names.get(guardian, guardian.replace("-", " ").title())) if guardian else ""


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
    display = row.source_name or row.topic_name or ""
    if row.topic_name and row.topic_name != display:
        display += f" · {row.topic_name}"
    return Cell(safe_text(display))


def reason(row: InboxRow, names: dict[str, str]) -> str:
    if row.destination.guardian and row.reason == f"{row.destination.guardian} is deleted":
        return f"{guardian_name(row.destination.guardian, names)} is deleted"
    if row.taken_guardian and row.reason.startswith(f"Taken by {row.taken_guardian},"):
        return f"Taken by {guardian_name(row.taken_guardian, names)},{row.reason.split(',', 1)[1]}"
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
    return [sender(row, names), address(row.destination, names), Cell(subject(row), below=[detail] if detail.text else [], word_limit=True), Cell(age, role="muted")]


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
