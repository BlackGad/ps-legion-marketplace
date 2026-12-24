import json
from pathlib import Path

import anyio

from legion.core._launch_record import SHORT_ID, GuardianLaunch
from legion.core._place import find_place
from legion.host._post_client import service_published
from legion.mcp._paging import Page, paged
from legion.mcp._threading import finish_in_thread
from legion.services.context._context import context_call, overseer_pack
from legion.mcp._context_mail import context_mail
from legion.services.sessions._reads import Reads
from legion.services.sessions._session_store import SessionStore
from legion.services.stores import Stores


async def read_context(stores: Stores, launch: GuardianLaunch, path: str | None, page: int, tag: str | None, max_tokens: int | None, *, attaching: bool = False) -> str | Page:
    home = stores.home
    reads = Reads(stores.sessions, launch)
    place = await finish_in_thread(lambda: find_place(Path(path), home)) if path is not None else None
    key = place.key if place else ""
    mail = "Post service is stopped."
    have_mail: anyio.Event | None = None

    async def packet() -> str | Page:
        generation = await finish_in_thread(lambda: reads.generation)
        pack = await finish_in_thread(lambda: overseer_pack(stores, launch, place, show_extras=tag is None))

        async def produce() -> str:
            if have_mail is not None:
                # The summary has already had the time spent building this page.
                with anyio.move_on_after(0.003):
                    await have_mail.wait()
            heading = "Repository mailbox" if place is not None else "Own mail"
            return f"{pack.text}\n## {heading}\n\n{mail}\n"

        async def complete() -> None:
            if not pack.unreadable:
                await finish_in_thread(lambda: reads.record(key, pack.read_tag, generation, repository=place.main if place else None))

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

    try:
        if tag is not None or not service_published(home):
            return await packet()

        mail = "Post did not answer in time. Use inbox to check letters."
        have_mail = anyio.Event()

        async def read_mail(done: anyio.Event) -> None:
            nonlocal mail
            mail = await context_mail(home, launch, place.main if place else None)
            done.set()

        result: Page | str | ValueError | None = None
        async with anyio.create_task_group() as requests:
            requests.start_soon(read_mail, have_mail)
            try:
                result = await packet()
            except ValueError as error:
                result = error
            requests.cancel_scope.cancel()
        assert result is not None
        if isinstance(result, ValueError):
            raise result
        return result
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
        return f"{json.dumps({'tags': part.tags})}\n\n{text}"

    return await paged("context", produce, home=sessions.home, scope=[launch.launch_id, "handoff", session], page=page, tag=tag, max_tokens=max_tokens)
