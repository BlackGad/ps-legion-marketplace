import json
from pathlib import Path

from legion.core._launch_record import SHORT_ID, GuardianLaunch
from legion.core._place import find_place
from legion.mcp._paging import Page, paged
from legion.mcp._threading import finish_in_thread
from legion.services.context._context import context_call, overseer_pack
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.sessions._reads import Reads
from legion.services.sessions._session_store import SessionStore


async def read_context(
    home: Path, launch: GuardianLaunch, path: str | None, page: int, tag: str | None, max_tokens: int | None, *, attaching: bool = False, guardian_store: GuardianStore, session_store: SessionStore
) -> str | Page:
    reads = Reads(home, launch, session_store=session_store)
    generation = await finish_in_thread(lambda: reads.generation)
    place = await finish_in_thread(lambda: find_place(Path(path), home)) if path is not None else None
    key = place.key if place else ""
    pack = await finish_in_thread(lambda: overseer_pack(home, launch, place, show_extras=tag is None, guardian_store=guardian_store, session_store=session_store))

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


async def read_session_handoff(home: Path, launch: GuardianLaunch, session: str, page: int, tag: str | None, max_tokens: int | None, *, session_store: SessionStore) -> str | Page:
    if not SHORT_ID.fullmatch(session):
        raise ValueError("Use the four-character short session ID to read a handoff.")
    record = await finish_in_thread(lambda: session_store.read_session(session))
    if not launch.session_id or record.guardian != launch.guardian:
        raise ValueError("Choose a session of this Guardian.")

    async def produce() -> str:
        part = await finish_in_thread(lambda: session_store.read_handoff(session))
        text = part.text if part.state == "ok" and part.text is not None else part.message
        if session != launch.session_id:
            return f"Handoff of session {session}, for information. It is not work for this session.\n\n{text}"
        if part.state == "damaged" and part.text is not None:
            text += f"\n\n{part.text}"
        return f"{json.dumps({'tags': part.tags})}\n\n{text}"

    return await paged("context", produce, home=home, scope=[launch.launch_id, "handoff", session], page=page, tag=tag, max_tokens=max_tokens)
