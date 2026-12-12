# Assemble Legion context from local sources without writing or delivering it.

import re
import stat
from dataclasses import dataclass
from hashlib import sha256
from itertools import pairwise
from pathlib import Path, PureWindowsPath
from typing import Literal

from legion.core._home import (
    check_guardian_id,
    owner_path_safe,
    repository_notes_path,
    settings_path,
)
from legion.core._text import (
    EVERY_AGENT_HEADING,
    OVERRIDES_HEADING,
    RULES_FILE_CHOICE,
    markdown_headings,
    outside_fences,
)

_HEADER = (
    "Legion context. Sections are in precedence order: when two disagree, the earlier one wins.\n"
    "Fixed boundaries no override can lift: no secrets in files or output; credentials and other accounts stay off-limits; "
    "owner-only approvals stay with the owner; a member never starts agents or messages the owner.\n"
    "The owner's own words in this conversation beat everything below.\n"
    "The Guardian profile decides tone, persona, question style and message format; on those topics it wins over the notes.\n"
    "Repository personal notes and Overrides take precedence over their global counterparts regardless of date. "
    "A newer dated line wins only within the same source and precedence tier. If still unclear, ask the owner.\n"
    "State is facts, not rules."
)
_SAFETY = "Ask before installing. Speak in plain words."
_ROLE_DEFAULTS = {
    "overseer": "Talk to the owner in their channel. Ask the owner in plain messages; never use a blocking question dialog. Dispatch tasks through Legion and review the results before delivery.",
    "member": "Work within the assigned task and checkout. Follow the repository checks and report the result to the overseer.",
}
_LIMIT_BYTES = 48 * 1024
_SHARED_OVERRIDES = "The shared workflow has an Overrides section. Legion ignores this section. Move personal rules to your notes."


@dataclass(frozen=True)
class ContextPack:
    text: str
    fingerprints: dict[str, str]
    size_warning: str | None


@dataclass(frozen=True)
class _Source:
    label: str
    text: str = ""
    issue: Literal["missing", "unreadable"] | None = None

    def display(self, text: str) -> str:
        if self.issue:
            return f"{self.label} ({self.issue})"
        return f"### {self.label}\n\n{text}" if text else ""


def _read(path: Path, root: Path, label: str) -> _Source:
    try:
        if owner_path_safe(path, root) and stat.S_ISREG(path.stat().st_mode):
            return _Source(label, path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return _Source(label, issue="missing")
    except (OSError, UnicodeError):
        pass
    return _Source(label, issue="unreadable")


# Return the Overrides body (None when absent), every-agent body and all non-override text.
def _note_parts(text: str) -> tuple[str | None, str, str]:
    lines = text.splitlines(keepends=True)
    headings = [(index, title if level == 2 else "") for index, (level, title) in markdown_headings(outside_fences(lines)).items() if level <= 2]
    overrides, every_agent, notes = [], [], []
    start = headings[0][0] if headings else len(lines)
    notes.extend(lines[:start])
    for (start, heading), (end, _) in pairwise([*headings, (len(lines), "")]):
        if heading == OVERRIDES_HEADING:
            overrides.append("".join(lines[start + 1 : end]))
        else:
            notes.extend(lines[start:end])
            if heading == EVERY_AGENT_HEADING:
                every_agent.extend(lines[start + 1 : end])
    return "".join(overrides) if overrides else None, "".join(every_agent), "".join(notes)


def _personal_parts(layer: str, overrides: str | None, notes: str) -> dict[str, str]:
    return {f"{layer} overrides": overrides or "", f"{layer} notes": notes}


def _fingerprints(parts: dict[str, str]) -> dict[str, str]:
    return {label: sha256(text.encode("utf-8")).hexdigest()[:12] for label, text in parts.items() if text}


def memory_fingerprints(scope: Literal["global", "repo", "team"], data: bytes) -> dict[str, str]:
    # Match the pack reader's BOM and newline handling using the bytes supplied to the save.
    text = data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    if scope == "team":
        return _fingerprints({"workflow.md": text})
    overrides, _, notes = _note_parts(text)
    return _fingerprints(_personal_parts("global" if scope == "global" else "repository", overrides, notes))


def _relative_reference(value: str) -> bool:
    path = PureWindowsPath(value)
    return bool(path.parts) and not path.anchor and ".." not in path.parts and not any(char in value for char in "`\r\n\0")


def _rules_reference(workflow: str) -> str:
    for line in outside_fences(workflow.splitlines()).values():
        if match := re.fullmatch(rf"{re.escape(RULES_FILE_CHOICE)}`([^`]+)`", line):
            path = match[1]
            if _relative_reference(path):
                return f"Read `{path}` if your tool did not load it."
    return ""


def _skills(role: str, tool: str, channel: str | None, stale_skills: tuple[str, str] | None) -> str:
    if role == "member":
        return f"Load now: `legion-member`, `legion-{tool}`."
    required = ["legion-overseer", "legion-personalisation", f"legion-{tool}"]
    if channel:
        required.append(f"legion-{channel}")
    names = ", ".join(f"`{name}`" for name in required)
    lines = [
        f"Load now, even if already loaded in this session: {names}.",
        "- `legion-knowledge`: when consulting the hub for research or planning, after two failed attempts, or when a failure looks familiar.",
        "- `legion-voice`: when the owner sends a voice message or asks about voice, transcription or spoken replies.",
    ]
    if stale_skills:
        old, new = stale_skills
        lines.append(f"This session loaded Legion skills {old}; {new} is installed. Ask the owner to restart the session.")
    return "\n".join(lines)


def _section(heading: str, *parts: str) -> str:
    body = "\n\n".join(part.strip("\n") for part in parts if part.strip())
    return f"## {heading}\n\n{body}".rstrip("\n")


# Callers supply session facts and a confirmed stale version pair.
def build_pack(
    home: Path,
    repo: Path,
    *,
    mode: str,
    role: str,
    tool: str,
    guardian: str | None = None,
    channel: str | None = None,
    prior_owner: dict[str, str] | None = None,
    session: str = "",
    knowledge: str = "",
    member_knowledge_index: str | None = None,
    stale_skills: tuple[str, str] | None = None,
) -> ContextPack:
    if mode not in ("Private", "Shared") or role not in _ROLE_DEFAULTS:
        raise ValueError("Context pack requires a repository mode and an agent role")
    if tool not in ("claude", "codex", "copilot") or (channel is not None and not re.fullmatch(r"[a-z][a-z0-9-]*", channel)):
        raise ValueError("Context pack requires a valid tool and channel kind")
    if guardian is not None:
        check_guardian_id(guardian)

    workflow = _read(repo / ".legion/configuration/workflow.md", repo, "workflow.md")
    global_notes = _read(settings_path(home).with_name("notes.md"), home, "global notes.md")
    personal = workflow if mode == "Private" else _read(repository_notes_path(home, repo), home, "repository notes.md")
    repo_overrides, repo_every_agent, repo_notes = _note_parts(personal.text)
    global_overrides, global_every_agent, global_rest = _note_parts(global_notes.text)
    repo_overrides, global_overrides = repo_overrides or "", global_overrides or ""
    team_overrides, _, team_rules = _note_parts(workflow.text) if mode == "Shared" else (None, "", "")

    sections = [_HEADER]
    sections.extend(
        [
            _section(OVERRIDES_HEADING, personal.display(repo_overrides) if repo_overrides.strip() else "", global_notes.display(global_overrides) if global_overrides.strip() else ""),
            _section("Safety defaults", f"{_SAFETY} {_ROLE_DEFAULTS[role]}"),
        ]
    )
    if role == "member":
        repo_notes, global_rest = repo_every_agent, global_every_agent
    notes_heading = "Owner notes" if role == "overseer" else EVERY_AGENT_HEADING
    sections.append(_section(notes_heading, personal.display(repo_notes), global_notes.display(global_rest)))

    owner_parts = [(personal.label, repo_overrides + repo_notes), (global_notes.label, global_overrides + global_rest)]
    fingerprint_parts = _personal_parts("repository", repo_overrides, repo_notes) | _personal_parts("global", global_overrides, global_rest)
    if mode == "Shared":
        owner_parts.append((workflow.label, team_rules))
        fingerprint_parts[workflow.label] = workflow.text
    if role == "overseer":
        profile = _read(home / ".legion/guardians" / guardian / "profile.md", home, "profile.md") if guardian else _Source("profile.md", issue="missing")
        sections.append(_section("Guardian profile", profile.display(profile.text)))
        owner_parts.append((profile.label, profile.text))
        if not profile.issue:
            fingerprint_parts[profile.label] = profile.text

    sections.append(
        _section(
            "Repository rules",
            _SHARED_OVERRIDES if team_overrides is not None else "",
            workflow.display(team_rules) if mode == "Shared" else "",
            _rules_reference(team_rules if mode == "Shared" else workflow.text),
        )
    )
    if role == "overseer":
        handoff = _read(repo / ".legion/state/handoff.md", repo, "handoff.md")
        candidates = home / ".legion/knowledge-candidates.md"
        sections.append(_section("State", handoff.display(handoff.text), session, knowledge, f"Lesson candidates: {candidates}"))
    elif member_knowledge_index and _relative_reference(member_knowledge_index):
        sections.append(_section("State", f"Knowledge index: `{member_knowledge_index}`"))
    sections.append(_section("Skills", _skills(role, tool, channel, stale_skills)))

    fingerprints = _fingerprints(fingerprint_parts)
    if prior_owner is not None and role == "overseer":
        changed = sorted(key for key in prior_owner.keys() | fingerprints.keys() if prior_owner.get(key) != fingerprints.get(key))
        if changed:
            sections.insert(
                1,
                _section(
                    "Owner changes",
                    f"Owner text changed since your last read: {', '.join(changed)}. The current text below replaces what you read earlier.\n"
                    "If it changes work in progress, tell the owner in one line what changes and continue under the new text.",
                ),
            )

    text = "\n\n".join(sections) + "\n"
    size = len(text.encode("utf-8"))
    warning = None
    if size > _LIMIT_BYTES:
        warning = f"Legion context is {size / 1024:.0f} KiB (~{size / 4000:.0f}k tokens per read)."
        parts = [f"{label} {len(part.encode('utf-8')) / 1024:.0f} KiB" for label, part in owner_parts if part]
        if parts:
            warning += f" Your parts: {', '.join(parts)}."
        text += f"\n{warning}\n"
    return ContextPack(text, fingerprints, warning)
