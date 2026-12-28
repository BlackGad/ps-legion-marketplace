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
_BULLET = re.compile(r"^[-*+](?:[ \t]+|$)(.*)$")
_MARKDOWN_LINK = re.compile(r"\[([^\]]*)\]\(<?([a-z][a-z0-9+.-]*://[^\s<>]*?)>?\)(?!\))", re.IGNORECASE)
_LINK = re.compile(r"<?([a-z][a-z0-9+.-]*://[^\s<>]+)>?", re.IGNORECASE)


# One thing that a Guardian needs from the owner.
@dataclass(frozen=True)
class HandoffLine:
    text: str
    details: str = ""
    link: str | None = None


def _url(found: str) -> str:
    # Punctuation and closing marks after a link belong to the sentence around it.
    while found and (found[-1] in ".,;:!*\"'`" or (found[-1] in ")]" and found.count(found[-1]) > found.count("(" if found[-1] == ")" else "["))):
        found = found[:-1]
    return found


def _safe_link(url: str) -> bool:
    try:
        parts = urlsplit(url)
        _ = parts.port  # An invalid port raises.
    except ValueError:
        return False
    # A user name, password or query part can carry a key. A browser reads a backslash as a slash.
    return parts.scheme.lower() in ("http", "https") and bool(parts.hostname) and "@" not in parts.netloc and "?" not in url.partition("#")[0] and "\\" not in url


# Handoff text as the dashboard may show it: no unsafe link, and control characters as codes.
def _shown(line: str) -> str:
    def keep(found: re.Match[str]) -> str:
        url = _url(found[1])
        return found[0] if _safe_link(url) else found[1][len(url) :]

    return safe_text(_LINK.sub(keep, safe_text(line))).rstrip()


def _section(lines: list[str], visible: dict[int, str], title: str) -> range:
    headings = markdown_headings(visible)
    start = next((index for index, heading in headings.items() if heading == (2, title)), None)
    if start is None:
        return range(0)
    return range(start + 1, next((index for index, (level, _) in headings.items() if index > start and level <= 2), len(lines)))


def activity_line(text: str) -> str | None:
    lines = text.splitlines()
    visible = outside_fences(lines)
    for index in _section(lines, visible, "Now"):
        if index in visible and lines[index].startswith("Activity:"):
            activity = _shown(lines[index].removeprefix("Activity:")).strip()
            return activity if activity.rstrip(".").casefold() not in ("", "none") else None
    return None


def _need(block: list[str]) -> HandoffLine | None:
    first = _MARKDOWN_LINK.sub(r"\1 <\2>", block[0]).strip()
    if first.rstrip(".").casefold() in ("", "none"):
        return None
    title = _shown(first).strip()
    link = None
    if (found := next(reversed(list(_LINK.finditer(title))), None)) and not title[found.end() :].strip(" ."):
        link = _url(found[1])
        title = title[: found.start()].rstrip(" :,-") or link
    details = "\n".join(_shown(line) for line in dedent("\n".join(block[1:]).expandtabs()).split("\n"))
    return HandoffLine(title or "A line with a removed link", details.strip("\n"), link)


# The top bullets under `## Needs you`. Their indented lines are the full question.
def needs_you_lines(text: str) -> list[HandoffLine]:
    lines = text.splitlines()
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
