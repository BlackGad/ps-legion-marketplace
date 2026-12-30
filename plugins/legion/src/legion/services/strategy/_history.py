# One history file for each closed work item: its name, its text and reading it back.
#
# history/<YYYYMMDD-HHMM>-<kind>[-<slug>].md starts with a header between two `---` lines: the mark first, then one
# `name: <JSON on one line>` per fact, so no value can end the header. The header holds facts for the list; the body tells the story.

import json
import os
import re
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import (
    Any,
    Literal,
    Optional,
    cast,
)

from pydantic import (
    BaseModel,
    Field,
    TypeAdapter,
    model_validator,
)

from legion.core._strategy_models import (
    ArtifactIds,
    ClosedItem,
    TaskKey,
    TimestampId,
    UtcTime,
)
from legion.services.strategy._write_models import Content

Kind = Literal["goal", "milestone", "task", "backlog"]
MARK = "legion-history: 1"
NOT_RECORDED = "not recorded"
OWNER_HEADING = "## Owner's words"
INSIDE_HEADING = "## Inside"
INSIDE_ITEM = re.compile(r"(?:### Milestone: |#### Task ([1-9][0-9]*(?:\.[1-9][0-9]*)*): )(.+)")
_INSIDE_ITEM_BYTES = re.compile(INSIDE_ITEM.pattern.encode())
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
    return _behind_quote(content.words.decode("utf-8").replace("\r\n", "\n"))


# What the file says about one item. `outcome` and `why` are given for the closed item itself; an item inside tells
# what is stored.
# Hand-built, reason: the names depend on the item's kind and state.
def _facts(content: Content, outcome: Optional[str] = None, why: Optional[str] = None, finished: Optional[str] = None) -> dict[str, Any]:
    place, item = content.place, content.item
    outcome = outcome or item.status
    # Hand-built, reason: JSON values of several types.
    facts: dict[str, Any] = {"id": f"{place.milestone}/{item.id}" if place.kind == "task" else item.id, "title": item.title}
    facts["outcome"] = outcome
    facts["finished"] = finished or getattr(item, "finished_at", None)
    facts["waitingOn"] = getattr(item, "waiting_on", None)
    facts["description"] = getattr(item, "description", None)
    facts["result" if outcome == "done" else "reason"] = why or getattr(item, "result", None) or NOT_RECORDED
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
def text(contents: list[Content], outcome: str, why: str, closed: str, *, finished: str | None) -> bytes:
    head, *inside = contents
    facts = _facts(head, outcome, why, finished)
    header = {"kind": head.place.kind, **facts, "closed": closed}
    # One list in the header: the item's own artifacts, then those of everything inside.
    if artifacts := list(dict.fromkeys(identifier for content in contents for identifier in content.item.artifact_ids)):
        header["artifactIds"] = artifacts
    parts = ["\n".join(["---", MARK, *_lines(header), "---"]), f"# {head.item.title}", OWNER_HEADING, _words(head)]
    if inside:
        parts.append(INSIDE_HEADING)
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
    closed: UtcTime
    finished: object = None
    result: str = ""
    reason: str = ""
    artifact_ids: ArtifactIds = Field(default_factory=list, alias="artifactIds")

    @model_validator(mode="after")
    def _id_form(self) -> "_Header":
        TypeAdapter(TaskKey if self.kind == "task" else TimestampId).validate_python(self.id)
        return self


# The kind a file's name says it records, or None for a name no history file has.
def closed_kind(name: str) -> Optional[Kind]:
    matched = _NAME.fullmatch(name)
    return cast(Kind, matched[1]) if matched else None


# What lay inside, by the headings `text` wrote. The owner's words stand behind `>`, so none of them count.
def _inside(body: list[bytes]) -> str:
    inside = False
    milestones = tasks = 0
    for line in body:
        if inside and line.startswith((b"## ", b"# ")):
            break
        if line == INSIDE_HEADING.encode():
            inside = True
        if inside and (item := _INSIDE_ITEM_BYTES.fullmatch(line)):
            if item[1]:
                tasks += 1
            else:
                milestones += 1
    found = [("milestone", milestones), ("task", tasks)]
    return " · ".join(f"{number} {word}{'' if number == 1 else 's'}" for word, number in found if number)


def read_fact(line: str) -> tuple[str, Any]:
    key, _, value = line.partition(": ")
    return key, json.loads(value)


# The closed item a file records, or None for a file without the mark: somebody's own note.
def read(name: str, data: bytes) -> Optional[ClosedItem]:
    lines = [line.removesuffix(b"\r") for line in data.split(b"\n")]
    if len(lines) < 2 or lines[0] != b"---" or not lines[1].startswith(b"legion-history:"):
        return None
    if lines[1] != MARK.encode() or b"---" not in lines[2:]:
        raise ValueError("not a history header this version reads")
    values = {}
    end = lines.index(b"---", 2)
    for line in lines[2:end]:
        key, value = read_fact(line.decode("utf-8"))
        values[key] = value
    header = _Header.model_validate(values)
    if closed_kind(name) != header.kind:
        raise ValueError(f"the file name does not fit a closed {header.kind}")
    first, second = (header.reason, header.result) if header.outcome in ("dropped", "removed") else (header.result, header.reason)
    why = " ".join((first or second or NOT_RECORDED).split())
    inside = _inside(lines[end + 1 :])
    # Parsing refuses an impossible date, so such a file counts as damaged.
    datetime.fromisoformat(header.closed)
    finished = None
    if header.finished is not None:
        # Old files can have a filing time without a usable finish time.
        with suppress(ValueError):
            finished = datetime.fromisoformat(TypeAdapter(UtcTime).validate_python(header.finished))
    return ClosedItem(
        id=header.id,
        artifact_ids=header.artifact_ids,
        kind=header.kind,
        title=header.title,
        date=header.closed[:10],
        outcome=header.outcome,
        why=why,
        closed=header.closed,
        finished=finished,
        file=f"history/{name}",
        inside=inside,
    )
