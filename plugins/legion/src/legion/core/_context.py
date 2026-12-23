# Build a session's context and identify the answers it needs to read.

import json
from pathlib import Path

from legion.core._home import guardian_profile
from legion.core._knowledge_index import baseline_notice, knowledge_hub
from legion.core._launch_record import GuardianLaunch, tool_hooks
from legion.core._pack import ContextPack, build_base_pack, build_place_pack
from legion.core._place import Place, find_place
from legion.core._reads import Reads


def overseer_pack(home: Path, launch: GuardianLaunch, place: Place | None = None, *, launch_place: Place | None = None, show_knowledge: bool = True) -> ContextPack:
    if place is not None:
        hooks = tool_hooks(launch.tool)
        rules = hooks.get("rulesFile", "")
        if launch_place is None and rules and launch.repo.is_dir():
            launch_place = find_place(launch.repo, home)
        prefix = hooks.get("importPrefix", "") if hooks.get("expandsRuleImports") else ""
        return build_place_pack(home, place, launch_place=launch_place, auto_rules=rules, import_prefix=prefix)
    knowledge = ""
    if show_knowledge and (hub := knowledge_hub(str(home))) is not None:
        knowledge = f"Knowledge hub index: {hub / '_index.md'}"
        if notice := baseline_notice(hub):
            knowledge += f"\n{notice}"
    channel = f"Connected channel: {launch.channel}." if launch.channel else "Console only: no channel connected."
    session = f"Guardian launch: {launch.tool}/{launch.account}.\nYou are Guardian {launch.guardian}; profile: {guardian_profile(home, launch.guardian)}\n{channel}"
    return build_base_pack(
        home,
        launch.guardian,
        tool=launch.tool,
        channel=launch.channel_kind or None,
        session=session,
        knowledge=knowledge,
        reread="After your tool shortens the conversation, reread the base and your current place from page 1 before continuing work.",
    )


def context_call(path: Path | None = None) -> str:
    if path is None:
        return "`context({})` or `legion mcp context`"
    return f"""`context({json.dumps({"path": str(path)}, ensure_ascii=False)})` or `legion mcp context -p path "{path}"`"""


def read_prompt(calls: list[str]) -> str:
    return f"Read current context with {' and '.join(calls)}. Follow next through every page."


def required_reads(home: Path, launch: GuardianLaunch, places: list[Place], *, hours: int = 0, launch_place: Place | None = None, problems: list[str] | None = None) -> list[str]:
    # Writes refuse unreadable files. The turn-end hook can report them alongside due reads.
    reads = Reads(home, launch)
    if places and launch_place is None and launch.repo.is_dir():
        launch_place = find_place(launch.repo, home)
    places_by_key = {place.key: place for place in places}
    packs = {"": overseer_pack(home, launch, show_knowledge=False)}
    packs.update({key: overseer_pack(home, launch, place, launch_place=launch_place) for key, place in places_by_key.items()})
    unreadable = dict.fromkeys(message for pack in packs.values() for message in pack.unreadable.values())
    if problems is None and unreadable:
        raise ValueError("\n".join(unreadable))
    if problems is not None:
        problems.extend(unreadable)

    missing = reads.missing({key: pack.read_tag for key, pack in packs.items() if not pack.unreadable}, hours)
    return [context_call(places_by_key[key].worktree if key else None) for key in packs if key in missing]
