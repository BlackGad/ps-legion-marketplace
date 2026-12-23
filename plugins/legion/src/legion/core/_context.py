# Build a session's context and identify the answers it needs to read.

import json
from pathlib import Path

from legion.core._knowledge_index import knowledge_hub
from legion.core._launch_context import guardian_text, manual_reread
from legion.core._launch_record import GuardianLaunch, tool_hooks
from legion.core._pack import ContextPack, build_base_pack, build_place_pack
from legion.core._place import Place, find_place
from legion.core._reads import Reads


def overseer_pack(home: Path, launch: GuardianLaunch, place: Place | None = None) -> ContextPack:
    if place is not None:
        rules = tool_hooks(launch.tool).get("rulesFile", "")
        launch_place = find_place(launch.repo, home) if rules and launch.repo.is_dir() else None
        return build_place_pack(home, place, launch_place=launch_place, auto_rules=rules)
    hub = knowledge_hub(str(home))
    session = f"Guardian launch: {launch.tool}/{launch.account}.\n{guardian_text(home, launch)}"
    return build_base_pack(
        home,
        launch.guardian,
        tool=launch.tool,
        channel=launch.channel_kind or None,
        session=session,
        knowledge=f"Knowledge hub index: {hub / '_index.md'}" if hub is not None else "",
        reread=manual_reread(launch.tool),
    )


def context_call(path: Path | None = None) -> str:
    if path is None:
        return "`context({})` or `legion mcp context`"
    return f"`context({json.dumps({'path': str(path)}, ensure_ascii=False)})`"


def read_prompt(calls: list[str]) -> str:
    return f"Read current context with {' and '.join(calls)}. Follow next through every page."


def required_reads(home: Path, launch: GuardianLaunch, places: list[Place], *, hours: int = 0) -> list[str]:
    reads = Reads(home, launch)
    calls = []
    if not reads.current("", overseer_pack(home, launch).read_tag, hours):
        calls.append(context_call())
    for place in places:
        if not reads.current(place.key, overseer_pack(home, launch, place).read_tag, hours):
            calls.append(context_call(place.worktree))
    return calls
