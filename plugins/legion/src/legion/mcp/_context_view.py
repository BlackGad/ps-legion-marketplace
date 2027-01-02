import json
from pathlib import Path

from legion.core._launch_record import SHORT_ID, GuardianLaunch
from legion.core._place import find_place
from legion.mcp._context_mail import context_mail
from legion.mcp._paging import Page, paged
from legion.mcp._threading import finish_in_thread
from legion.services.context._context import context_call, overseer_pack
from legion.services.repository._project_list import ProjectList
from legion.services.sessions._reads import Reads
from legion.services.sessions._silent_hooks import silent_hook_warning
from legion.services.sessions._session_store import SessionStore
from legion.services.stores import Stores


async def read_context(stores: Stores, launch: GuardianLaunch, path: str | None, page: int, tag: str | None, max_tokens: int | None, *, attaching: bool = False) -> str | Page:
    home = stores.home
    reads = Reads(stores.sessions, launch)
    place = await finish_in_thread(lambda: find_place(Path(path), home)) if path is not None else None
    key = place.key if place else ""

    try:
        generation = await finish_in_thread(lambda: reads.generation)
        pack = await finish_in_thread(lambda: overseer_pack(stores, launch, place, show_extras=tag is None))

        async def produce() -> str:
            mail = await context_mail(home, launch, place.main if place else None)
            heading = "Repository mailbox" if place is not None else "Own mail"
            warning = await finish_in_thread(lambda: silent_hook_warning(home, launch))
            text = f"{pack.text}\n## {heading}\n\n{mail}\n"
            return f"{warning}\n\n{text}" if warning else text

        def record_read() -> None:
            reads.record(key, pack.read_tag, generation, repository=place.main if place else None)
            if place is not None:
                stores.sessions.add_conversation_project(launch, place.main)
                if place.sealed:
                    ProjectList(home).add(place.main)

        async def complete() -> None:
            if not pack.unreadable:
                await finish_in_thread(record_read)

        # Required inputs stay in the read tag. Optional mail stays in the page-one snapshot.
        return await paged(
            "context",
            produce,
            home=home,
            scope=[launch.launch_id, generation, key, pack.read_tag],
            page=page,
            tag=tag,
            max_tokens=max_tokens,
            complete=complete,
            check_current_text=False,
        )

    except ValueError as error:
        if attaching:
            raise
        raise ValueError(f"{error} Call {context_call(place.worktree if place else None, open_chat=launch.open_chat)}.") from None


async def read_session_handoff(sessions: SessionStore, launch: GuardianLaunch, session: str, page: int, tag: str | None, max_tokens: int | None) -> str | Page:
    if not SHORT_ID.fullmatch(session):
        raise ValueError("Use the four-character short session ID to read a handoff.")
    record = await finish_in_thread(lambda: sessions.read(session))
    if not launch.session_id or record.guardian != launch.guardian:
        raise ValueError("Choose a session of this Guardian.")

    async def produce() -> str:
        part = await finish_in_thread(lambda: sessions.read_handoff(session))
        text = part.text if part.state == "ok" and part.text is not None else part.message
        if session != launch.session_id:
            return f"Handoff of session {session}, for information. It is not work for this session.\n\n{text}"
        if part.state == "damaged" and part.text is not None:
            text += f"\n\n{part.text}"
        answer = f"{json.dumps({'tags': part.tags})}\n\n{text}"
        warning = await finish_in_thread(lambda: silent_hook_warning(sessions.home, launch))
        return f"{warning}\n\n{answer}" if warning else answer

    return await paged("context", produce, home=sessions.home, scope=[launch.launch_id, "handoff", session], page=page, tag=tag, max_tokens=max_tokens)
