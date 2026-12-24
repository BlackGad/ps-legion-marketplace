from datetime import UTC, datetime

from legion.console import (
    Cell,
    Facts,
    Lines,
    ListPiece,
    Section,
    View,
)
from legion.services.post._inbox_models import InboxLetter, InboxListing, InboxRow
from legion.services.post._mailbox import Mailbox
from legion.services.sessions._session import activity_text


def safe_text(text: str) -> str:
    return "".join(char if char.isprintable() else char.encode("unicode_escape").decode("ascii") for char in text)


def subject(row: InboxRow) -> str:
    return safe_text(row.first_line) or "(no first line)"


def address(mailbox: Mailbox, *, full: bool = False) -> Cell:
    if not (mailbox.guardian or mailbox.repository):
        return Cell("nobody yet", role="low")
    parts = []
    if mailbox.guardian:
        parts.append(Cell(safe_text(mailbox.guardian), role="guardian"))
    if mailbox.repository:
        if parts:
            parts.append(Cell(" · "))
        parts.append(Cell(safe_text(str(mailbox.repository) if full else mailbox.repository.name)))
    return Cell(parts=parts)


def sender(row: InboxRow) -> Cell:
    return address(row.source) if row.source else Cell(safe_text(row.source_name or ""))


def columns(*, finished: bool) -> list[str]:
    return ["From", "For", "Letter", "Finished" if finished else "Age"]


def letter_cells(row: InboxRow, now: datetime) -> list[Cell]:
    at = datetime.fromtimestamp(row.saved_at, UTC)
    detail = Cell(safe_text(row.reason), role="low")
    age = activity_text(at, now).removeprefix("active ").removesuffix(" ago")
    if age == "yesterday":
        age = "1 day"
    if row.done_at is not None:
        age = activity_text(datetime.fromtimestamp(row.done_at, UTC), now, clock=True)
        note = f": {safe_text(row.note)}" if row.note else ""
        detail = Cell(f"{safe_text(row.taken_guardian or '')}{note}", role="muted")
    elif row.state == "taken" and not row.reason:
        detail = Cell(f"Taken by {safe_text(row.taken_guardian or '')}", role="muted")
    return [sender(row), address(row.destination), Cell(subject(row), below=[detail] if detail.text else []), Cell(age, role="muted")]


def inbox_view(data: InboxListing, now: datetime) -> View:
    return View([Section("Inbox"), Section("Needs you"), ListPiece(columns(finished=False), [letter_cells(row, now) for row in data.letters], empty="No letters need you.")])


def count_text(count: int) -> str:
    return f"{count} letter needs you" if count == 1 else f"{count} letters need you"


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


def letter_view(letter: InboxLetter, now: datetime, *, message: str = "", excerpt: bool = False) -> View:
    row = letter.row
    facts: dict[str, str | Cell] = {
        "From": sender(row),
        "For": address(row.destination, full=True),
        "Arrived": activity_text(datetime.fromtimestamp(row.saved_at, UTC), now, clock=True),
    }
    if letter.manifest.parts:
        facts["Files"] = ", ".join(f"{safe_text(part.display_name)}  {file_size(part.size)}" + (" (damaged)" if part.part_id in letter.damaged_parts else "") for part in letter.manifest.parts)
    if row.reason:
        facts["Needs you"] = Cell(safe_text(row.reason), role="low")
    if row.taken_at is not None:
        facts["Taken"] = f"{safe_text(row.taken_guardian or '')} · {activity_text(datetime.fromtimestamp(row.taken_at, UTC), now, clock=True)}"
    if row.done_at is not None:
        facts["Finished"] = f"{safe_text(row.taken_guardian or '')} · {activity_text(datetime.fromtimestamp(row.done_at, UTC), now, clock=True)}"
    if row.note:
        facts["Note"] = safe_text(row.note)
    if letter.replies:
        facts["Replies"] = ", ".join(subject(reply) for reply in letter.replies)
    text = letter.manifest.text.replace("\r\n", "\n")
    if excerpt:
        text = "\n".join(text.split("\n", 4)[:4])[:160] + "…"
    return View([Section(f"Inbox / {subject(row)}"), Section("Letter"), Facts(facts), Lines([safe_text(line) for line in text.split("\n")])], note=message)


def long_letter(letter: InboxLetter) -> bool:
    return len(letter.manifest.text) > 160 or letter.manifest.text.count("\n") > 4
