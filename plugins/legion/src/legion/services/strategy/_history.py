# One history file for each closed work item: its name, its text and reading it back.
#
# history/<YYYYMMDD-HHMM>-<kind>[-<slug>].md starts with a header between two `---` lines: the mark first, then one
# `name: <JSON on one line>` per fact, so no value can end the header. Only the header is read back; the body is for people.

import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, TypeAdapter, model_validator

from legion.core._strategy_models import ClosedItem, TaskKey, TimestampId
from legion.services.strategy._write_models import Content

Kind = Literal["goal", "milestone", "task", "backlog"]
MARK = "legion-history: 1"
NOT_RECORDED = "not recorded"
_NAME = re.compile(r"\d{8}-\d{4}-(goal|milestone|task|backlog)(-[a-z0-9-]+)?\.md")


def new_path(state: Path, kind: str, title: str, when: datetime) -> Path:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:30].rstrip("-")
    stem = "-".join(part for part in (when.strftime("%Y%m%d-%H%M"), kind, slug) if part)
    path, number = state / "history" / f"{stem}.md", 1
    while os.path.lexists(path):
        number += 1
        path = path.with_name(f"{stem}-{number}.md")
    return path


def quote(text: str) -> str:
    # Split on line feeds only: other separators, such as U+2028, stay part of their line.
    return "\n".join(f"> {line}" if line else ">" for line in (line.removesuffix("\r") for line in text.removesuffix("\n").split("\n")))


# Every line of a companion stands behind `>`; lines that already do, such as the owner's words, stay as they are.
def _behind_quote(text: str) -> str:
    return "\n".join(line if line.startswith(">") else quote(line) for line in text.removesuffix("\n").split("\n"))


def _words(content: Content) -> str:
    if content.words is None or not content.words.strip():
        return quote(NOT_RECORDED)
    try:
        return _behind_quote(content.words.decode("utf-8").replace("\r\n", "\n"))
    except UnicodeDecodeError:
        name = content.place.companion
        assert name is not None
        raise ValueError(f"{name.relative_to(content.place.state).as_posix()} is not UTF-8 text; save it as UTF-8, commit, then retry") from None


# What the file says about one item. `outcome` and `why` are given for the closed item itself; an item inside tells
# what is stored.
# Hand-built, reason: the names depend on the item's kind and state.
def _facts(content: Content, outcome: Optional[str] = None, why: Optional[str] = None, finished: Optional[str] = None) -> dict[str, Any]:
    place, item = content.place, content.item
    outcome = outcome or (item.status if item.status in ("done", "dropped") else None)
    # Hand-built, reason: JSON values of several types.
    facts: dict[str, Any] = {"id": f"{place.milestone}/{item.id}" if place.kind == "task" else item.id, "title": item.title}
    if outcome:
        facts["outcome"] = outcome
        facts["finished"] = finished or getattr(item, "finished_at", None)
    else:
        facts["status"] = item.status
        facts["waitingOn"] = item.waiting_on
    facts["description"] = getattr(item, "description", None)
    if outcome:
        facts["result" if outcome == "done" else "reason"] = getattr(item, "result", None) or why or NOT_RECORDED
    facts["stage"] = getattr(item, "stage", None)
    external = getattr(item, "external", None)
    facts["tracker"] = external.model_dump(mode="json", exclude_none=True) if external else None
    facts["fromBacklog"] = getattr(item, "from_backlog", None)
    if place.kind == "backlog":
        facts["origin"], facts["parkedBecause"] = item.origin, item.reason
    return {name: value for name, value in facts.items() if value is not None}


# Hand-built, reason: the facts of any kind of item.
def _lines(facts: dict[str, Any], prefix: str = "") -> list[str]:
    return [f"{prefix}{name}: {json.dumps(value, ensure_ascii=False)}" for name, value in facts.items()]


# `contents` is the closed item, then everything inside it. `finished` replaces the stored time of the closed item.
def text(contents: list[Content], outcome: str, why: str, closed: str, *, finished: Optional[str], parent: Optional[str], link: Optional[str]) -> bytes:
    head, *inside = contents
    facts = _facts(head, outcome, why, finished)
    header = {"kind": head.place.kind, **facts, "closed": closed, **({"parent": parent} if parent is not None else {})}
    parts = ["\n".join(["---", MARK, *_lines(header), "---"]), f"# {head.item.title}", "## Owner's words", _words(head)]
    stored = getattr(head.item, "result", None)
    if stored and why.strip() and why.strip() != stored.strip():
        parts += ["## Closing note", quote(why.strip())]
    if link:
        parts += ["## Evidence", f"- [{link}](<{link}>)"]
    if inside:
        parts.append("## Inside")
    for content in inside:
        entry = _facts(content)
        title = entry.pop("title")
        heading = f"#### Task {content.item.id}" if content.place.kind == "task" else "### Milestone"
        parts += [f"{heading}: {title}", "\n".join(_lines(entry, "- ")), _words(content)]
    return ("\n\n".join(parts) + "\n").encode("utf-8")


class _Header(BaseModel):  # Unknown names are ignored.
    kind: Kind
    id: str
    title: str
    outcome: str
    closed: str
    result: str = ""
    reason: str = ""
    parent: str = ""

    @model_validator(mode="after")
    def _id_form(self) -> "_Header":
        TypeAdapter(TaskKey if self.kind == "task" else TimestampId).validate_python(self.id)
        return self


# The closed item a file records, or None for a file without the mark: somebody's own note.
def read(name: str, data: bytes) -> Optional[ClosedItem]:
    start = data.split(b"\n", 2)
    if len(start) < 2 or start[0].rstrip(b"\r") != b"---" or not start[1].startswith(b"legion-history:"):
        return None
    lines = [line.removesuffix("\r") for line in data.decode("utf-8").split("\n")]
    if lines[1] != MARK or "---" not in lines[2:]:
        raise ValueError("not a history header this version reads")
    values = {}
    for line in lines[2 : lines.index("---", 2)]:
        key, _, value = line.partition(": ")
        values[key] = json.loads(value)
    header = _Header.model_validate(values)
    matched = _NAME.fullmatch(name)
    if matched is None or matched[1] != header.kind:
        raise ValueError(f"the file name does not fit a closed {header.kind}")
    why = " ".join((header.result or header.reason or NOT_RECORDED).split())
    return ClosedItem(id=header.id, kind=header.kind, title=header.title, date=header.closed[:10], outcome=header.outcome, why=why, parent=header.parent, file=f"history/{name}")
