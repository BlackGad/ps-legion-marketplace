import json
from pathlib import Path

import anyio

from legion.core._context import context_call, overseer_pack
from legion.core._launch_record import GuardianLaunch
from legion.core._place import find_place
from legion.core._reads import Reads
from legion.core._session_handoff import read_handoff
from legion.core._session_store import SHORT_ID, read_session
from legion.mcp._paging import Page, paged
from legion.mcp._threading import finish_in_thread


async def read_context(home: Path, launch: GuardianLaunch, path: str | None, page: int, tag: str | None, max_tokens: int | None, *, attaching: bool = False) -> str | Page:
    reads = Reads(home, launch)
    generation = await anyio.to_thread.run_sync(lambda: reads.generation)
    place = await anyio.to_thread.run_sync(lambda: find_place(Path(path), home)) if path is not None else None
    key = place.key if place else ""
    pack = await anyio.to_thread.run_sync(lambda: overseer_pack(home, launch, place, show_extras=tag is None))

    async def produce() -> str:
        return pack.text

    async def complete() -> None:
        if not pack.unreadable:
            await finish_in_thread(lambda: reads.record(key, pack.read_tag, generation))

    try:
        # The base read tag covers required text. Its optional text stays as it was on page one.
        return await paged(
            "context",
            produce,
            home=home,
            scope=[launch.launch_id, generation, key, pack.read_tag],
            page=page,
            tag=tag,
            max_tokens=max_tokens,
            complete=complete,
            check_current_text=place is not None,
        )
    except ValueError as error:
        if attaching:
            raise
        raise ValueError(f"{error} Call {context_call(place.worktree if place else None, open_chat=launch.open_chat)}.") from None


async def read_session_handoff(home: Path, launch: GuardianLaunch, session: str, page: int, tag: str | None, max_tokens: int | None) -> str | Page:
    if not SHORT_ID.fullmatch(session):
        raise ValueError("Use the four-character short session ID to read a handoff.")
    record = await anyio.to_thread.run_sync(read_session, home, session)
    if not launch.session_id or record.guardian != launch.guardian:
        raise ValueError("Choose a session of this Guardian.")

    async def produce() -> str:
        part = await anyio.to_thread.run_sync(read_handoff, home, session)
        text = part.text if part.state == "ok" and part.text is not None else part.message
        if session != launch.session_id:
            return f"Handoff of session {session}, for information. It is not work for this session.\n\n{text}"
        if part.state == "damaged" and part.text is not None:
            text += f"\n\n{part.text}"
        return f"{json.dumps({'tags': part.tags})}\n\n{text}"

    return await paged("context", produce, home=home, scope=[launch.launch_id, "handoff", session], page=page, tag=tag, max_tokens=max_tokens)
