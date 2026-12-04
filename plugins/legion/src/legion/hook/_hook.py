# The session-start hook: tells a new session whether it is a legion member or in an orchestrated repo.
# Every session waits for it, so it uses only the standard library and the stdlib-only lease and update modules.

import json
import os
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, TextIO

from legion.core._home import (
    check_guardian_id,
    guardian_profile,
    home_path,
    resolve_directory,
    same_path,
    settings_path,
)
from legion.core._launch_record import LAUNCH_ID, PAIRING, read_guardian_launch
from legion.core._lease_record import LeaseUnreadableError, read_lease
from legion.core._plugin import PLUGIN_ROOT
from legion.services.installation import _update

MEMBER = (
    "legion: you are a legion member. Load the legion-member skill to read your task from LEGION_TASK and follow it. "
    "Do not load legion-overseer. A summoned unit cannot summon: never start other agents. "
    "Read installed skills and plugin files in place. Keep interactive programs, real agent CLIs, credentials, session history, and other accounts' folders off-limits."
)
MEMBER_WITHOUT_TASK = "legion: LEGION_ROLE=member without LEGION_TASK; ignored."
ORCHESTRATED = "legion: this repo is orchestrated. Say continue to act as the overseer."
NO_GUARDIAN = "No Guardian: this session was not started by legion here."
LEASE_NOTES = {
    "holder": " An overseer lease names `{tool}/{account}`.",
    "unreadable": " Overseer lease file unreadable.",
}
MAX_TOPIC_LINES = 40
MAX_BLOCK_CHARS = 4000
MEMBER_KNOWLEDGE = "Before you start, open only the notes whose titles match your task; do not read the whole hub."
OVERSEER_KNOWLEDGE = "Read the matching notes before research, after two failed attempts, and when a failure looks familiar; cite the note."
BASELINE_BUNDLE = Path("skills/legion-knowledge/baseline/docs/knowledge/legion-baseline/checkpoint.json")
BASELINE_RECORD = ".legion-baseline.json"
BASELINE_TOPIC = re.compile(r"legion-baseline-[0-9a-f]{12}", re.IGNORECASE)
CHECKPOINT_ID = re.compile(r"sha256:([0-9a-f]{12})[0-9a-f]{52}")
FAILURE = "legion: mode detection failed; continuing without mode context."


@dataclass(frozen=True)
class HookInput:
    cwd: Optional[str] = None

    @classmethod
    def from_json(cls, text: str) -> "HookInput":
        data = json.loads(text)
        if not isinstance(data, dict):
            raise TypeError("hook input is not a JSON object")
        cwd = data.get("cwd")
        if cwd is not None and not isinstance(cwd, str):
            raise TypeError("hook input cwd is not text")
        return cls(cwd or None)


def main(argv: list[str]) -> int:
    as_json = argv[-2:] == ["--format", "context-json"]
    try:
        text = mode_text(session_folder(sys.stdin), os.environ)
    except Exception:
        text = FAILURE  # Mode detection must never stop a session from starting.
    if as_json:
        write_line(json.dumps({"additionalContext": text}, separators=(",", ":")) if text else "{}")
    elif text:
        write_line(text)
    return 0


# A title or path outside the console code page becomes "?" instead of stopping the hook.
def write_line(text: str) -> None:
    encoding = sys.stdout.encoding or "utf-8"
    sys.stdout.write((text + "\n").encode(encoding, errors="replace").decode(encoding))


def mode_text(folder: Path, environment: Mapping[str, str]) -> str:
    configured_home = environment.get("LEGION_HOME")
    if environment.get("LEGION_ROLE", "").lower() == "member":
        if not environment.get("LEGION_TASK"):
            return MEMBER_WITHOUT_TASK
        hub = knowledge_hub(configured_home)
        return MEMBER if hub is None else f"{MEMBER}\nKnowledge hub index: {hub / '_index.md'}\n{MEMBER_KNOWLEDGE}"
    repo = find_repo_root(folder)
    if not (repo / ".legion" / "state" / "handoff.md").exists():
        return ""
    lines = [ORCHESTRATED + lease_note(repo)]
    try:
        update = _update.get_update(PLUGIN_ROOT, Path(configured_home) if configured_home else None, cache_only=True)
        if update is not None and update.newer:
            lines.append(f'legion {update.available} is available (installed {update.installed}); say "update legion" to update.')
    except Exception:
        pass  # An update check failure keeps the mode guidance.
    text = " ".join(lines) + "\n" + guardian_note(repo, configured_home, environment.get(LAUNCH_ID, ""), environment.get(PAIRING, ""))
    hub = knowledge_hub(configured_home)
    return text if hub is None else f"{text}\n{hub_block(hub)}"


def guardian_note(repo: Path, configured_home: str | None, launch_id: str, pairing: str = "") -> str:
    if launch_id:
        try:
            home = Path(configured_home) if configured_home else Path.home()
            launch = read_guardian_launch(home, launch_id)
            if launch is not None and same_path(launch.repo, resolve_directory(repo)):
                if launch.channel:
                    channel = f"Connected channel: {launch.channel}."
                elif launch.lease.tool == "claude" and re.fullmatch(r"[a-z][a-z0-9-]*", pairing):
                    channel = f"Pairing channel {pairing}: run /telegram:access, then send the bot a message. Use legion-telegram to save the verified chat."
                else:
                    channel = "Console only: no channel connected."
                note = f"You are Guardian {launch.guardian}; profile: {guardian_profile(home, launch.guardian)}\n{channel}"
                if launch.channel:
                    try:
                        path = settings_path(home)
                        if path.stat().st_size <= 1024 * 1024:
                            rows = read_json(path).get("channels")
                            if isinstance(rows, list):
                                row = next((row for row in rows if isinstance(row, dict) and row.get("id") == launch.channel), {})
                                if row.get("greet") is True and row.get("guardian") == launch.guardian:
                                    check_guardian_id(launch.channel)
                                    note += f"\nOwed greeting on channel {launch.channel}: after legion lease take, greet in that chat in your voice, then run legion channel greeted {launch.channel}."
                    except (OSError, RuntimeError, TypeError, ValueError):
                        pass  # Keep launch identity when settings cannot be read.
                return note
        except (OSError, RuntimeError, ValueError):
            pass  # Keep the mode guidance if the home or Guardian path is unavailable.
    return NO_GUARDIAN


def lease_note(repo: Path) -> str:
    try:
        lease = read_lease(repo)
    except LeaseUnreadableError:
        return LEASE_NOTES["unreadable"]
    if lease is None:
        return ""
    # Only render identifiers in session context, where arbitrary lease text could act as instructions.
    if not all(re.fullmatch(r"[a-z][a-z0-9-]*", value) for value in (lease.tool, lease.account)):
        return LEASE_NOTES["unreadable"]
    return LEASE_NOTES["holder"].format(tool=lease.tool, account=lease.account)


# The session folder may be below the repository root; the nearest .legion/state or .git marks the root.
def find_repo_root(folder: Path) -> Path:
    for candidate in (folder, *folder.parents):
        if (candidate / ".legion" / "state").exists() or (candidate / ".git").exists():
            return candidate
    return folder


# Hook runners pass the session as JSON on stdin; its cwd is the session folder, which may differ from ours.
def session_folder(stdin: Optional[TextIO]) -> Path:
    if stdin is not None and not stdin.isatty():
        try:
            cwd = HookInput.from_json(stdin.buffer.read().decode("utf-8-sig")).cwd
        except (ValueError, TypeError):
            cwd = None
        if cwd and Path(cwd).exists():
            return Path(cwd)
    return Path.cwd()


# The hub path when the owner turned knowledge on and the hub folder exists; anything unreadable counts as off.
def knowledge_hub(configured_home: Optional[str]) -> Optional[Path]:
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


def read_json(path: Path) -> dict[str, object]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise TypeError("not a JSON object")
    return data


# The whole block is bounded: at most MAX_TOPIC_LINES topics and MAX_BLOCK_CHARS characters of topic lines.
def hub_block(hub: Path) -> str:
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
    return "\n".join(lines)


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
