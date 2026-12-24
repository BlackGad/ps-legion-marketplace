# Build a session's context and identify the answers it needs to read.

import json
from pathlib import Path
from unicodedata import category

from legion.core._knowledge_index import baseline_notice, knowledge_hub
from legion.core._launch_record import GuardianLaunch, tool_hooks
from legion.core._place import Place, find_place
from legion.services.context._pack import ContextPack, build_base_pack, build_place_pack
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.sessions._reads import Reads
from legion.services.sessions._session import activity_text
from legion.services.sessions._session_store import SessionStore


def _one_line(text: str, limit: int = 120) -> str:
    plain = " ".join("".join(char for char in text if char.isspace() or category(char) not in {"Cc", "Cf", "Cs"}).split())
    return plain if len(plain) <= limit else plain[: limit - 1] + "…"


def _handoff_summary(launch: GuardianLaunch, *, session_store: SessionStore) -> str:
    if not launch.session_id:
        return ""
    own = session_store.read_handoff(launch.session_id)
    lines = ["## Handoff", ""]
    if own.state == "missing":
        lines.extend([json.dumps({"tags": own.tags}), ""])
    lines.extend(["### Now", "", own.message, "", "### Other sessions", ""])
    others = [session for session in session_store.list_sessions(lambda _: None) if session.guardian == launch.guardian and session.id != launch.session_id][:5]
    if not others:
        return "\n".join([*lines, "None."])
    lines.extend(['For information about their work. To read one in full, call `context({"handoff_session":"<short ID>"})`.', ""])
    for session in others:
        part = session_store.read_handoff(session.id)
        if part.state == "damaged":
            preview = "Damaged handoff. That session can repair it."
        elif part.state == "unreadable":
            preview = "Could not read this handoff. Retry the read."
        else:
            preview = part.message
        title = _one_line(session.title or "untitled")
        lines.append(f"    {session.id} · {title} · {activity_text(session.last_activity)} · {_one_line(preview)}")
    return "\n".join(lines)


def overseer_pack(
    home: Path, launch: GuardianLaunch, place: Place | None = None, *, launch_place: Place | None = None, show_extras: bool = True, guardian_store: GuardianStore, session_store: SessionStore
) -> ContextPack:
    if place is not None:
        hooks = {} if launch.open_chat else tool_hooks(launch.tool)
        rules = hooks.get("rulesFile", "")
        if launch_place is None and rules and launch.repo.is_dir():
            launch_place = find_place(launch.repo, home)
        prefix = hooks.get("importPrefix", "") if hooks.get("expandsRuleImports") else ""
        return build_place_pack(home, place, launch_place=launch_place, auto_rules=rules, import_prefix=prefix)
    knowledge = ""
    if show_extras and (hub := knowledge_hub(str(home))) is not None:
        knowledge = f"Knowledge hub index: {hub / '_index.md'}"
        if notice := baseline_notice(hub):
            knowledge += f"\n{notice}"
    session = f"Guardian launch: {launch.tool}/{launch.account or 'account unknown'}.\nYou are Guardian {launch.guardian}; profile: {guardian_store.guardian_profile(launch.guardian)}"
    if not launch.open_chat:
        channel = f"Connected channel: {launch.channel}." if launch.channel else "Console only: no channel connected."
        session += f"\n{channel}"
    reread = "After your tool shortens the conversation, reread the base and your current place from page 1 before continuing work."
    if launch.open_chat:
        reread += " Pass your call ID as session. Keep it, with your short ID, in any summary of this chat."
    return build_base_pack(
        home,
        launch.guardian,
        tool=None if launch.tool in ("shell", "unknown") else launch.tool,
        channel=launch.channel_kind or None,
        session=session,
        handoff=_handoff_summary(launch, session_store=session_store) if show_extras else "",
        knowledge=knowledge,
        reread=reread,
        guardian_store=guardian_store,
    )


def context_call(path: Path | None = None, *, open_chat: bool = False) -> str:
    if open_chat:
        arguments = {"session": "<call ID>"}
        if path is not None:
            arguments["path"] = str(path)
        return f"`context({json.dumps(arguments, ensure_ascii=False)})`"
    if path is None:
        return "`context({})` or `legion mcp context`"
    return f"""`context({json.dumps({"path": str(path)}, ensure_ascii=False)})` or `legion mcp context -p path "{path}"`"""


def read_prompt(calls: list[str]) -> str:
    return f"Read current context with {' and '.join(calls)}. Follow next through every page."


def required_reads(
    home: Path,
    launch: GuardianLaunch,
    places: list[Place],
    *,
    hours: int = 0,
    launch_place: Place | None = None,
    problems: list[str] | None = None,
    guardian_store: GuardianStore,
    session_store: SessionStore,
) -> list[str]:
    # Writes refuse unreadable files. The turn-end hook can report them alongside due reads.
    reads = Reads(home, launch, session_store=session_store)
    if places and launch_place is None and launch.repo.is_dir():
        launch_place = find_place(launch.repo, home)
    places_by_key = {place.key: place for place in places}
    packs = {"": overseer_pack(home, launch, show_extras=False, guardian_store=guardian_store, session_store=session_store)}
    packs.update({key: overseer_pack(home, launch, place, launch_place=launch_place, guardian_store=guardian_store, session_store=session_store) for key, place in places_by_key.items()})
    unreadable = dict.fromkeys(message for pack in packs.values() for message in pack.unreadable.values())
    if problems is None and unreadable:
        raise ValueError("\n".join(unreadable))
    if problems is not None:
        problems.extend(unreadable)

    missing = reads.missing({key: pack.read_tag for key, pack in packs.items() if not pack.unreadable}, hours)
    return [context_call(places_by_key[key].worktree if key else None, open_chat=launch.open_chat) for key in packs if key in missing]
