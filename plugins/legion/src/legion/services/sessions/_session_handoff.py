import re
from dataclasses import dataclass
from pathlib import Path
from textwrap import dedent
from typing import Literal
from urllib.parse import urlsplit

from legion.core._text import (
    markdown_headings,
    outside_fences,
    safe_text,
    text_tag,
)

type HandoffState = Literal["ok", "missing", "empty", "damaged", "unreadable"]
HANDOFF_FILE = "handoff.md"
_RESTORE = "Restore a regular UTF-8 file beginning with `## Now`."
_LINE_END = re.compile(r"\r\n|\r|\n")
_BULLET = re.compile(r"^[-*+](?:[ \t]+|$)(.*)$")
# It stands at the start or after a space. Neither part may hold "[", so the work grows with the length of the line.
_MARKDOWN_LINK = re.compile(r"(?<![^ ])\[([^\[\]]*)\]\(<?([^ <>\[\]]*?)>?\)(?!\))")
# A plain ASCII name or an address in brackets, and a port. No other letters that look alike, no "%" and no user name.
_HOST = re.compile(r"(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\])(?::[0-9]*)?")


# One thing that a Guardian needs from the owner.
@dataclass(frozen=True)
class HandoffLine:
    text: str
    details: str = ""
    link: str | None = None
    answers: tuple[str, ...] = ()
    unused_answers: int = 0


def _safe_link(url: str) -> bool:
    try:
        parts = urlsplit(url)
        _ = parts.port  # An invalid port raises.
    except ValueError:
        return False
    # A query part can carry a key. A browser reads a backslash as a slash.
    return parts.scheme in ("http", "https") and bool(_HOST.fullmatch(parts.netloc)) and "?" not in url.partition("#")[0] and "\\" not in url


# The link of one word: the word without the punctuation that closes its sentence and without its brackets.
def _checked(word: str) -> str | None:
    end, unopened = len(word), word.count(")") - word.count("(")
    while end and (word[end - 1] in ".,;:!?*\"'`" or (word[end - 1] == ")" and unopened > 0)):
        unopened -= word[end - 1] == ")"
        end -= 1
    url = word[:end]
    for opening, closing in ("()", "<>"):
        if url.startswith(opening) and url.endswith(closing):
            url = url[1:-1]
    return url if _safe_link(url) else None


# `[words](url)` as words and address. Words that look like an address give way, so only the real one stands.
def _spelled(found: re.Match[str]) -> str:
    words, url = found[1], found[2]
    if "://" not in url:
        return found[0]
    return f"<{url}>" if "://" in words else f"{words} <{url}>"


# Saved text as the dashboard may show it: control characters as codes, and every word with `://` is a checked link or removed.
def shown_text(line: str) -> str:
    text = _MARKDOWN_LINK.sub(_spelled, safe_text(line))
    return " ".join("[link removed]" if "://" in word and _checked(word) is None else word for word in text.split(" ")).rstrip()


# The lines of one section. Only a heading in the first column starts or ends it.
def _section(lines: list[str], visible: dict[int, str], title: str) -> range:
    headings = {index: heading for index, heading in markdown_headings(visible).items() if lines[index].startswith("#")}
    start = next((index for index, heading in headings.items() if heading == (2, title)), None)
    if start is None:
        return range(0)
    return range(start + 1, next((index for index, (level, _) in headings.items() if index > start and level <= 2), len(lines)))


def _need(block: list[str]) -> HandoffLine | None:
    title = shown_text(block[0]).strip()
    if title.rstrip(".").casefold() in ("", "none"):
        return None
    body = "\n".join(block[1:])
    lines = body.rstrip("\n \t").split("\n")
    last_line = lines[-1].lstrip(" \t")
    answers: tuple[str, ...] = ()
    if last_line.startswith("Answers:") and len(lines) - 1 in outside_fences(lines):
        choices = tuple(choice.strip() for choice in last_line.removeprefix("Answers:").split("|", 4))
        if len(choices) <= 4 and len(set(choices)) == len(choices) and all(1 <= len(choice) <= 40 and "`" not in choice and shown_text(choice) == choice for choice in choices):
            answers = choices
            body = "\n".join(lines[:-1])
    details = "\n".join(shown_text(line) for line in dedent(body.expandtabs()).split("\n")).strip("\n")
    head, _, last = title.rstrip(" .").rpartition(" ")
    link = _checked(last) if "://" in last else None
    # The title loses a link that stands by itself.
    if link and last in (link, f"<{link}>", f"({link})"):
        title = head.rstrip(" :,-") or link
    unused = sum(bool(re.search(r"\bAnswers:", line)) for line in block) - bool(answers)
    return HandoffLine(title, details, link, answers, unused)


# The top bullets under `## Needs you`. Their indented lines are the full question.
def needs_you_lines(text: str) -> list[HandoffLine]:
    lines = _LINE_END.split(text)
    visible = outside_fences(lines)
    blocks: list[list[str]] = []
    open_block = False
    for index in _section(lines, visible, "Needs you"):
        line = lines[index]
        if index in visible and (bullet := _BULLET.match(line)):
            blocks.append([bullet[1]])
            open_block = True
        elif open_block and (not line.strip() or line[0] in " \t"):
            blocks[-1].append(line)
        else:
            open_block = False
    return [need for block in blocks if (need := _need(block))]


@dataclass(frozen=True)
class SessionHandoff:
    path: Path
    state: HandoffState
    text: str | None = None
    now: str = ""
    repair: str = ""
    whole: bool = True  # False when the size limit cut the text or some of it could not be decoded.

    @property
    def tags(self) -> dict[str, str]:
        if self.state == "missing":
            return {HANDOFF_FILE: "none"}
        return {HANDOFF_FILE: text_tag(self.text)} if self.text is not None else {}

    @property
    def message(self) -> str:
        if self.state == "damaged":
            return f"Session {self.path.parent.name} has a damaged handoff at {self.path}. {self.repair or _RESTORE}"
        if self.state == "unreadable":
            return f"Could not read the handoff at {self.path}. Retry the read. If it still fails, check access to the file."
        if self.state == "missing":
            return "No handoff saved for this session."
        if self.state == "empty":
            return "This session's handoff is empty."
        return self.now or "This session's Now section is empty."
