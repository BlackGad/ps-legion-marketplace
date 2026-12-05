import re
from dataclasses import dataclass
from pathlib import Path

from legion.core._home import home_path, settings_path
from legion.core._plugin import PLUGIN_ROOT
from legion.core._text import read_json


MAX_TOPIC_LINES = 40
MAX_BLOCK_CHARS = 4000
OVERSEER_KNOWLEDGE = "Read the matching notes before research, after two failed attempts, and when a failure looks familiar; cite the note."
BASELINE_BUNDLE = Path("skills/legion-knowledge/baseline/docs/knowledge/legion-baseline/checkpoint.json")
BASELINE_RECORD = ".legion-baseline.json"
BASELINE_TOPIC = re.compile(r"legion-baseline-[0-9a-f]{12}", re.IGNORECASE)
CHECKPOINT_ID = re.compile(r"sha256:([0-9a-f]{12})[0-9a-f]{52}")


# The hub path when the owner turned knowledge on and the hub folder exists; anything unreadable counts as off.
def knowledge_hub(configured_home: str | None) -> Path | None:
    try:
        home = Path(configured_home) if configured_home else Path.home()
        if read_json(settings_path(home)).get("knowledgeEnabled") is not True:
            return None
        pointer = read_json(home / ".config" / "llm-wiki" / "config.json")
        value = pointer.get("hub_path") or pointer.get("resolved_path") or "~/.legion/knowledge"
        hub = home_path(str(value), home)
        return hub if hub.is_dir() else None
    except (OSError, RuntimeError, ValueError, TypeError, AttributeError):
        return None


@dataclass(frozen=True)
class KnowledgeBlock:
    text: str
    partial: bool


# The whole block is bounded: at most MAX_TOPIC_LINES topics and MAX_BLOCK_CHARS characters of topic lines.
def hub_block(hub: Path) -> KnowledgeBlock:
    imported_id, active_topic = active_baseline(hub) or (None, None)
    folders = topic_folders(hub, active_topic)
    names_only = len(folders) > MAX_TOPIC_LINES
    left_out = names_only
    lines = [f"Knowledge hub: {hub}"]
    room = MAX_BLOCK_CHARS
    for folder in folders[:MAX_TOPIC_LINES]:
        line = f"- {topic_title(folder)}"
        if room < len(line) + 1:
            left_out = True
            break
        titles = [] if names_only else topic_articles(folder)
        shown = []
        for title in titles:
            if len(line) + 1 + len("; ".join([*shown, title])) + 1 > room:
                left_out = True
                break
            shown.append(title)
        if shown:
            line += ": " + "; ".join(shown)
        room -= len(line) + 1
        lines.append(line)
    if left_out:
        lines.append(f"more in {hub / '_index.md'}")
    lines.append(OVERSEER_KNOWLEDGE)
    if notice := baseline_notice(imported_id):
        lines.append(notice)
    return KnowledgeBlock("\n".join(lines), left_out)


# An unreadable bundle says nothing.
def baseline_notice(imported_id: str | None) -> str | None:
    try:
        shipped = read_json(PLUGIN_ROOT / BASELINE_BUNDLE).get("checkpoint_id")
    except (OSError, ValueError, TypeError):
        return None
    match = CHECKPOINT_ID.fullmatch(shipped) if isinstance(shipped, str) else None
    if match is None or shipped == imported_id:
        return None
    return f'Legion baseline {match[1]} (shipped lessons and methods) is not imported; follow legion-knowledge "Baseline".'


def active_baseline(hub: Path) -> tuple[str, str] | None:
    try:
        record = read_json(hub / BASELINE_RECORD)
        checkpoint_id = record.get("checkpointId")
        if not isinstance(checkpoint_id, str) or (match := CHECKPOINT_ID.fullmatch(checkpoint_id)) is None:
            return None
        topic = f"legion-baseline-{match[1]}"
        path = hub / "topics" / topic
        if record.get("topic") == topic and path.is_dir() and not (path.is_symlink() or path.is_junction()):
            return checkpoint_id, topic
    except (OSError, ValueError, TypeError):
        pass
    return None


# Each topic folder is a wiki: its title is the first heading of its _index.md, its articles are the table rows of two indexes.
def topic_folders(hub: Path, active_topic: str | None) -> list[Path]:
    try:
        return sorted(path for path in (hub / "topics").iterdir() if not path.name.startswith(".") and (path.name == active_topic or not BASELINE_TOPIC.fullmatch(path.name)) and path.is_dir())
    except OSError:
        return []


def topic_articles(folder: Path) -> list[str]:
    return [title for index in ("topics", "concepts") for title in article_titles(folder / "wiki" / index / "_index.md")]


def topic_title(folder: Path) -> str:
    for line in read_lines(folder / "_index.md"):
        if line.startswith("# ") and line[2:].strip():
            return clean(line[2:])
    return clean(folder.name)


def article_titles(index: Path) -> list[str]:
    titles = []
    for line in read_lines(index):
        match = re.match(r"\|\s*\[([^\]]+)\]\([^)]*\)\s*\|", line)
        if match:
            titles.append(clean(match.group(1)))
    return titles


def read_lines(path: Path) -> list[str]:
    try:
        return path.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, ValueError):
        return []


# Titles come from files; keep each to one short plain line.
def clean(text: str) -> str:
    return " ".join(text.split())[:80]
