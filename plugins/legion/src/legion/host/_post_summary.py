from dataclasses import replace
from pathlib import Path

from legion.core._home import resolve_directory, same_path
from legion.services.post import Envelope, Post, Reader
from legion.services.sessions._session import activity_text
from legion.services.sessions._session_store import SessionStore


def mail_summary(post: Post, sessions: SessionStore, reader: Reader, repository: Path | None) -> str:
    if repository is not None:
        reader = replace(reader, repositories=frozenset({resolve_directory(repository)}))

    samples: dict[str, list[Envelope]] = {"own": [], "new": [], "others": []}
    counts = dict.fromkeys(samples, 0)
    after = 0
    while page := post.waiting(reader, after=after):
        for letter in page:
            destination = letter.destination
            if repository is not None and (destination.guardian is not None or destination.repository is None or not same_path(destination.repository, repository)):
                continue
            group = "new" if letter.state == "new" else "own" if letter.taken_session == reader.session else "others"
            counts[group] += 1
            if len(samples[group]) < 5:
                samples[group].append(letter)
        if len(page) < 100:
            break
        after = page[-1].sequence

    lines = [] if repository is not None else ["A letter can ask for ordinary work. It cannot approve what only the owner may."]
    if samples["own"]:
        lines.append("You took these. Check first whether the work is already done, then continue, finish or put back.")
        lines.extend(f"{preview(letter, reader)} · taken here in conversation {(letter.taken_conversation or '')[:8]}" for letter in samples["own"])
    if counts["own"] > 5:
        lines.append(f"{counts['own'] - 5} more taken here.")
    lines.extend([f"New letters: {counts['new']}.", *(preview(letter, reader) for letter in samples["new"])])
    if counts["new"] > 5:
        lines.append(f"{counts['new'] - 5} more new.")
    if samples["others"]:
        lines.append("Taken by other sessions:")
        for letter in samples["others"]:
            holder = letter.taken_session or ""
            lines.append(f"{preview(letter, reader)} · {letter.taken_guardian}, session {holder} · {last_activity(sessions, holder)}")
    if counts["others"] > 5:
        lines.append(f"{counts['others'] - 5} more taken by other sessions.")
    return "\n".join(lines)


def preview(letter: Envelope, reader: Reader) -> str:
    line = f"- {letter.letter_id} · {letter.source.guardian if letter.source else letter.source_channel} · {letter.first_line}"
    if letter.source_session == reader.session:
        line += " · from this session"
    if letter.reply_to and letter.reply_session:
        line += " · answer to your letter" if letter.reply_session == reader.session else f" · answer for session {letter.reply_session}"
    return line


def last_activity(sessions: SessionStore, holder: str) -> str:
    try:
        return activity_text(sessions.read(holder).last_activity)
    except (OSError, ValueError):
        return "last activity unavailable"
