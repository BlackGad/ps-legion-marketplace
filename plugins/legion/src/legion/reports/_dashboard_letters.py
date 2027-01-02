from collections.abc import Callable
from datetime import UTC, datetime

from legion.console._list_filter import ListFilter
from legion.reports._dashboard_work import count
from legion.reports._inbox_view import guardian_name
from legion.services.dashboard._models import Dashboard
from legion.services.post.letters import InboxRow


def letter_rows(data: Dashboard, letters: list[InboxRow], file_count: Callable[[str], int], cut: list[str]) -> dict:
    names = {guardian.id: guardian.name for guardian in data.guardians}
    labels = {"needs": "Needs you", "work": "Waiting and in work", "done": "Finished"}
    counts = dict.fromkeys(labels, 0)
    year = data.read_at.astimezone().year
    rows = []
    for letter in letters:
        group = "done" if letter.state == "done" else "needs" if letter.reason else "work"
        counts[group] += 1
        sender = letter.source_name or letter.topic_name or "Unknown sender"
        if letter.source and letter.source.guardian:
            sender = names.get(letter.source.guardian, letter.source.guardian)
        elif letter.source and letter.source.repository:
            sender = letter.source.repository.name
        guardian = letter.destination.guardian or letter.taken_guardian
        project = letter.destination.repository
        receiver = " · ".join(name for name in (names.get(guardian, guardian) if guardian else "", project.name if project else "") if name) or "Unassigned"
        reason = letter.reason
        if letter.attention and letter.attention.kind == "taken" and letter.taken_guardian:
            reason = letter.attention.text(names.get(letter.taken_guardian, letter.taken_guardian))
        files = file_count(letter.letter_id)
        received = datetime.fromtimestamp(letter.saved_at, UTC).astimezone()
        written = f"{received:%a} {received.day} {received:%b}"
        if received.year != year:
            written += f" {received.year}"
        rows.append(
            {
                "id": "letter:" + letter.letter_id,
                "title": letter.first_line or "Letter",
                "subtitle": f"{sender} → {receiver}",
                "mark": "letter",
                "tags": ("all", group),
                "value": reason or {"new": "Waiting", "taken": "In work", "done": "Finished"}[letter.state],
                "tally": count(files, "file") if files else "",
                "received": f"{written}, {received:%H:%M}",
                "revision": letter.revision,
                "state": letter.state,
                "guardian": letter.destination.guardian,
                "takenBy": guardian_name(letter.taken_guardian, names) if letter.state == "taken" else "",
            }
        )
    filters = [ListFilter("all", "All", len(rows))]
    filters.extend(ListFilter(key, title, counts[key]) for key, title in labels.items() if counts[key])
    return {"rows": rows, "filters": filters, "empty": "No letters.", "cut": cut}
