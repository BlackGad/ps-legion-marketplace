import hashlib
import json
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, nullcontext
from datetime import datetime
from functools import partial
from pathlib import Path
from time import monotonic, time
from uuid import uuid4

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from legion.core._home import resolve_directory
from legion.core._launch_record import GuardianLaunch
from legion.core._launch_writer import publish_launch
from legion.host._container import known_address, session_activity
from legion.host._door import open_app
from legion.host._post_notices import PostNotices
from legion.host._program_events import ProgramEvents
from legion.host._service_state import ServiceState
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.post.channels import (
    Binding,
    Channel,
    Pick,
    Safe,
    SkillLibrary,
    SkillSource,
    Topic,
    TopicChange,
)
from legion.services.post.letters import Mailbox, PostServices, open_post
from legion.services.repository._repository import PROJECT_FILE
from legion.services.sessions._launch_session import open_chat_launch
from legion.services.sessions._session import Session
from legion.services.sessions._session_store import SessionStore
from legion.services.stores import Stores


def http_for(client: TestClient) -> httpx.Client:
    # Starlette uses httpx2. Give Legion's clients their own httpx requests and responses.
    def request_to_door(request: httpx.Request) -> httpx.Response:
        response = client.request(request.method, str(request.url), headers=request.headers.raw, content=request.read())
        return httpx.Response(response.status_code, headers=response.headers.raw, content=response.content)

    return httpx.Client(transport=httpx.MockTransport(request_to_door), base_url=str(client.base_url))


def open_test_app(
    state: ServiceState,
    stop: Callable[[], None],
    stores: Stores,
    post: PostServices | AbstractContextManager[PostServices | None] | None,
    events: ProgramEvents | None = None,
    *,
    notices: PostNotices | None = None,
    library: SkillLibrary | None = None,
    safe: Safe,
    clock: Callable[[], float] = monotonic,
) -> AbstractContextManager[FastAPI]:
    opening = nullcontext(post) if post is None or isinstance(post, PostServices) else post
    return open_app(
        state, stop, stores, opening, notices or PostNotices(stores.sessions, lambda *_: False, lambda _: True), events or ProgramEvents(), library or SkillLibrary(stores.home), safe, clock
    )


def open_test_post(
    home: Path,
    *,
    session_exists: Callable[[str], bool],
    known: Callable[[Mailbox], bool] | None = None,
    activity: Callable[[str], datetime | None] | None = None,
    clock: Callable[[], float] = time,
    guardian_exists: Callable[[str], bool] = lambda _: True,
    repository_root: Callable[[Path], Path] = resolve_directory,
    letter_notice: Callable[[Mailbox, str, str | None], bool] = lambda *_: True,
    entries_ready: Callable[[str], None] = lambda _: None,
    messages_per_minute: int = 60,
    waiting_per_topic: int = 1000,
) -> AbstractContextManager[PostServices]:
    stores = Stores(home)
    return open_post(
        home,
        known=known or partial(known_address, stores),
        activity=activity or partial(session_activity, stores),
        session_exists=session_exists,
        clock=clock,
        guardian_exists=guardian_exists,
        repository_root=repository_root,
        letter_notice=letter_notice,
        entries_ready=entries_ready,
        messages_per_minute=messages_per_minute,
        waiting_per_topic=waiting_per_topic,
    )


def dropped_messages(post: PostServices, channel: str) -> int:
    with post.index.connection() as db:
        row = db.execute("SELECT dropped FROM channels WHERE id = ? AND removed = 0", [channel]).fetchone()
        assert row is not None
        return row["dropped"]


def set_test_channel(post: PostServices, channel: Channel) -> None:
    # Supply a channel configuration for tests that do not pair a skill or run a program.
    with post.channels.index.transaction() as db:
        db.execute("INSERT INTO channels(id, data) VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET data = excluded.data", [channel.id, channel.model_dump_json()])


TEST_BINDING = Binding(kind="fixture", title="Fixture", account="fixture", address="fixture", reference="a" * 32, revision="initial")


def skill_source(post: PostServices, channel: str) -> SkillSource:
    binding = post.channels.configuration(channel).binding
    assert binding is not None
    return SkillSource(channel, binding.revision)


def replace_test_pairing(post: PostServices, channel: Channel) -> None:
    assert channel.binding is not None
    post.channels.connect(channel, replace_key=True)


def set_test_topic(post: PostServices, channel: str, topic: Topic) -> None:
    current = next((item for item in post.topics.saved_topics(channel) if item.id == topic.id), None)
    guardians = topic.guardians
    repositories = topic.repositories
    same_purpose = current is not None and current.purpose == topic.purpose
    previous_guardians = current.guardians if current is not None and same_purpose else frozenset() if topic.purpose == "talk" else None
    previous_repositories = current.repositories if current is not None and same_purpose else frozenset() if topic.purpose == "leave" else None
    single = topic.purpose != "follow"
    guardian_picks = picks(previous_guardians, guardians, single=single)
    repository_picks = picks(None if previous_repositories is None else frozenset(map(str, previous_repositories)), None if repositories is None else frozenset(map(str, repositories)), single=single)
    changes = TopicChange(
        name=topic.name,
        purpose=topic.purpose,
        guardians=next(guardian_picks, None),
        repositories=next(repository_picks, None),
        what_to_send=topic.what_to_send or "",
        what_comes_in=topic.what_comes_in or "",
    )
    post.topics.change_topic(channel, topic.id, changes)
    for pick in guardian_picks:
        post.topics.change_topic(channel, topic.id, TopicChange(guardians=pick))
    for pick in repository_picks:
        post.topics.change_topic(channel, topic.id, TopicChange(repositories=pick))


def picks(previous: frozenset[str] | None, selected: frozenset[str] | None, *, single: bool) -> Iterator[Pick]:
    if previous == selected:
        return
    if selected is None:
        yield Pick(action="any")
        return
    if single and selected:
        yield Pick(action="only", value=next(iter(selected)))
        return
    if previous is None and not selected:
        yield Pick(action="add", value="fixture")
        previous = frozenset({"fixture"})
    for value in sorted(selected - (previous or frozenset())):
        yield Pick(action="add", value=value)
    for value in sorted((previous or frozenset()) - selected):
        yield Pick(action="remove", value=value)


def mailbox(home: Path, name: str, guardian: str = "keeper") -> Path:
    repo = home / name
    project = repo / PROJECT_FILE
    project.parent.mkdir(parents=True)
    project.write_text('{"schemaVersion":1}', encoding="utf-8")
    profile = GuardianStore(home).guardian_profile(guardian)
    profile.parent.mkdir(parents=True, exist_ok=True)
    profile.write_text("Fixture guardian", encoding="utf-8")
    return repo


def caller(home: Path, repo: Path, *, guardian: str = "keeper", session: Session | None = None, open_chat: bool = False) -> GuardianLaunch:
    session = session or SessionStore(home).create_session(guardian, "codex", "fixture-account", repo, open_chat=open_chat)
    conversation = session.conversations[0]
    if open_chat:
        return open_chat_launch(session, conversation)
    identifier = uuid4().hex
    launch = GuardianLaunch(conversation.tool, conversation.account, identifier, guardian, repo, session_id=session.id, conversation_id=conversation.id, thread="fixture-thread")
    publish_launch(home, launch)
    return launch


def pack(destination: Path, *, guardian: str | None = "keeper", message_id: str = "send-1", **extra: str) -> dict[str, str]:
    return {
        "metadata": json.dumps(
            {
                "destination": {"repository": str(destination), "guardian": guardian},
                "message_id": message_id,
                "manifest": {
                    "text": "fixture private letter cid:note",
                    "parts": [
                        {"part_id": "note", "display_name": "note.bin", "size": 3, "digest": hashlib.sha256(b"\x00\xff\n").hexdigest()},
                    ],
                },
                **extra,
            }
        )
    }


PARTS = {"note": b"\x00\xff\n"}
LETTERS = "/post/letters"
CALL_HEADER = "Legion-Call-Id"
