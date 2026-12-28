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
# Neither part may hold "[", so a search ends at the next one and the work grows with the length of the line.
_MARKDOWN_LINK = re.compile(r"\[([^\[\]]*)\]\(<?([^ <>\[\]]*?)>?\)(?!\))")


# One thing that a Guardian needs from the owner.
@dataclass(frozen=True)
class HandoffLine:
    text: str
    details: str = ""
    link: str | None = None


def _safe_link(url: str) -> bool:
    try:
        parts = urlsplit(url)
        _ = parts.port  # An invalid port raises.
    except ValueError:
        return False
    # No host name is longer. A user name, password or query part can carry a key. A browser reads a backslash as a slash.
    host = parts.hostname
    return parts.scheme in ("http", "https") and bool(host) and len(host or "") <= 253 and "@" not in parts.netloc and "?" not in url.partition("#")[0] and "\\" not in url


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


# Handoff text as the dashboard may show it: control characters as codes, and every word with `://` is a checked link or removed.
def _shown(line: str) -> str:
    text = _MARKDOWN_LINK.sub(lambda found: f"{found[1]} <{found[2]}>" if "://" in found[2] else found[0], safe_text(line))
    return " ".join("[link removed]" if "://" in word and _checked(word) is None else word for word in text.split(" ")).rstrip()


# The lines of one section. Only a heading in the first column starts or ends it.
def _section(lines: list[str], visible: dict[int, str], title: str) -> range:
    headings = {index: heading for index, heading in markdown_headings(visible).items() if lines[index].startswith("#")}
    start = next((index for index, heading in headings.items() if heading == (2, title)), None)
    if start is None:
        return range(0)
    return range(start + 1, next((index for index, (level, _) in headings.items() if index > start and level <= 2), len(lines)))


def activity_line(text: str) -> str | None:
    lines = _LINE_END.split(text)
    visible = outside_fences(lines)
    for index in _section(lines, visible, "Now"):
        if index in visible and lines[index].startswith("Activity:"):
            activity = _shown(lines[index].removeprefix("Activity:")).strip()
            return activity if activity.rstrip(".").casefold() not in ("", "none") else None
    return None


# A name with other letters can look like a well-known one. Its ASCII form tells them apart.
def _ascii_host(link: str) -> str | None:
    host = urlsplit(link).hostname or ""
    if host.isascii():
        return None
    return ".".join(part if part.isascii() else "xn--" + part.encode("punycode").decode() for part in host.split("."))


def _need(block: list[str]) -> HandoffLine | None:
    title = _shown(block[0]).strip()
    if title.rstrip(".").casefold() in ("", "none"):
        return None
    details = "\n".join(_shown(line) for line in dedent("\n".join(block[1:]).expandtabs()).split("\n")).strip("\n")
    head, _, last = title.rstrip(" .").rpartition(" ")
    link = _checked(last) if "://" in last else None
    if link:
        # The title loses a link that stands by itself.
        if last in (link, f"<{link}>", f"({link})"):
            title = head.rstrip(" :,-") or link
        if host := _ascii_host(link):
            details = f"{details}\n\nLink host in ASCII: {host}".lstrip("\n")
    return HandoffLine(title, details, link)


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
