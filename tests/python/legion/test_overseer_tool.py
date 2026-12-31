import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier
from typing import IO, Any

import anyio
import pytest
import test_tools_index
from app_fakes import make_link
from launch_fakes import seed_guardian
from legion.core import _plugin, _validate
from legion.core._home import settings_path
from legion.core._launch_record import (
    LAUNCH_ID,
    GuardianLaunch,
    launch_path,
    read_guardian_launch,
)
from legion.core._launch_writer import publish_launch
from legion.core._place import find_place
from legion.core._text import text_tag
from legion.hook._hook import mode_text
from legion.mcp.server import build
from legion.services.context._context import overseer_pack, required_reads
from legion.services.guardians._guardian_caller import GuardianCaller
from legion.services.guardians._guardian_delete import delete_guardian
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.repository._repository import RepositoryError
from legion.services.sessions import _session_store
from legion.services.sessions._reads import Reads
from legion.services.sessions._session import activity_text
from legion.services.sessions._session_store import SessionStore
from legion.services.status._remember import remember
from legion.services.stores import Stores
from mcp.shared.memory import create_connected_server_and_client_session
from mcp.types import CallToolResult, Implementation, TextContent
from strategy_fixtures import track_scaffold


def answer(result: CallToolResult) -> str:
    return "\n".join(item.text for item in result.content if isinstance(item, TextContent))


plugin = test_tools_index.plugin


@pytest.mark.parametrize(
    ("name", "explicit", "expected"),
    [
        ("Quill-CLI", None, "quill"),
        ("quill CLI", None, "quill"),
        ("quills", None, "unknown"),
        ("quills", "quill", "quill"),
        ("legion-shell", None, "shell"),
        ("legion-shell", "quill", "quill"),
        ("claude-code", None, "claude"),
        ("codex-mcp-client", None, "codex"),
        ("copilot-cli", None, "copilot"),
        ("github-copilot-developer", None, "copilot"),
    ],
)
def test_open_chat_records_the_client_tool(tmp_path: Path, plugin: Path, monkeypatch: pytest.MonkeyPatch, name: str, explicit: str | None, expected: str) -> None:
    test_tools_index.write_page_tool(plugin, "Overseer only")
    monkeypatch.setattr(_plugin, "PLUGIN_ROOT", plugin)
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", plugin)
    seed_guardian(tmp_path, "river", "Review the work.")

    async def exercise() -> None:
        client_info = Implementation(name=name, version="1")
        async with create_connected_server_and_client_session(build(tmp_path), client_info=client_info) as client:
            result = await client.call_tool("overseer", {"guardian": "river", "path": str(tmp_path), "tool": explicit, "max_tokens": 0})
            assert not result.isError, answer(result)

    anyio.run(exercise)
    [session] = SessionStore(tmp_path).list_sessions(lambda _: None)
    assert session.conversations[0].tool == expected


def test_open_chat_names_a_deleted_session_and_cannot_write_guardian_notes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    track_scaffold(tmp_path)
    seed_guardian(home, "river", "Review the work.")
    session = SessionStore(home).create_session("river", "codex", "account-a", tmp_path)
    identifier = "a" * 32
    publish_launch(
        home,
        GuardianLaunch(
            session.conversations[0].tool,
            session.conversations[0].account,
            identifier,
            guardian=session.guardian,
            repo=tmp_path,
            session_id=session.id,
            conversation_id=session.conversations[0].id,
        ),
    )
    monkeypatch.setenv(LAUNCH_ID, identifier)
    stores = Stores(home)
    delete_guardian(stores, "river")
    removed = f"Session {session.id} was removed."

    async def exercise(expected: str) -> None:
        async with create_connected_server_and_client_session(build(home)) as client:
            assert not (await client.call_tool("status", {"repo": str(tmp_path)})).isError
            assert not (await client.call_tool("goals", {"action": "list", "repo": str(tmp_path)})).isError
            progress = await client.call_tool("dispatch", {"action": "progress", "id": "missing-run"})
            assert progress.isError
            assert "missing-run" in answer(progress)
            assert expected in answer(await client.call_tool("context"))
            note = await client.call_tool("context_write", {"action": "add", "text": "Keep reviewing the work.", "scope": "guardian"})
            assert note.isError
            assert expected in answer(note)
            result = await client.call_tool("overseer")
            assert result.isError
            assert expected in answer(result)

    anyio.run(exercise, removed)

    # A launch that adds its session after the deletion sweep still has no profile to write to.
    late = SessionStore(home).create_session("river", "codex", "account-a", tmp_path)
    publish_launch(
        home,
        GuardianLaunch(late.conversations[0].tool, late.conversations[0].account, identifier, guardian=late.guardian, repo=tmp_path, session_id=late.id, conversation_id=late.conversations[0].id),
    )
    with pytest.raises(RepositoryError, match="Guardian river has no profile"):
        remember(
            tmp_path,
            Stores(home),
            "Keep reviewing the work.",
            "guardian",
            GuardianCaller(SessionStore(home), {LAUNCH_ID: identifier}).find(),
        )
    assert list(GuardianStore(home).guardian_notes("river").parent.iterdir()) == []


@pytest.mark.parametrize(
    ("age", "label"),
    [
        (timedelta(hours=1), "active 1 hour ago"),
        (timedelta(hours=23, minutes=59), "active 23 hours ago"),
        (timedelta(days=1), "active yesterday"),
        (timedelta(days=3), "active 3 days ago"),
    ],
)
def test_activity_text_uses_hours_and_days(age: timedelta, label: str) -> None:
    now = datetime(2026, 1, 3, tzinfo=UTC)
    assert activity_text(now - age, now) == label


def test_call_succeeds_when_the_session_date_cannot_be_updated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    session = SessionStore(tmp_path).create_session("river", "codex", "account-a", tmp_path)
    identifier = "a" * 32
    publish_launch(
        tmp_path,
        GuardianLaunch(
            session.conversations[0].tool,
            session.conversations[0].account,
            identifier,
            guardian=session.guardian,
            repo=tmp_path,
            session_id=session.id,
            conversation_id=session.conversations[0].id,
        ),
    )
    launch = read_guardian_launch(tmp_path, identifier)
    assert launch is not None

    def deny_touch(_path: Path, _times: object) -> None:
        raise PermissionError("session date is busy")

    monkeypatch.setattr(_session_store, "utime", deny_touch)
    assert GuardianCaller(SessionStore(tmp_path), {LAUNCH_ID: identifier}).find(launch.call_id) == launch


def test_overseer_attaches_when_the_conversation_file_is_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    seed_guardian(home, "river", "Review the work.")
    store = SessionStore(home)
    session = store.create_session("river", "codex", "account-a", tmp_path)
    [conversation] = session.conversations
    identifier = "a" * 32
    publish_launch(home, GuardianLaunch("codex", "account-a", identifier, guardian="river", repo=tmp_path, session_id=session.id, conversation_id=conversation.id))
    path = store.sessions_folder() / session.id / "conversations" / f"{conversation.id}.json"
    path.unlink()
    monkeypatch.setenv(LAUNCH_ID, identifier)

    async def exercise() -> None:
        async with create_connected_server_and_client_session(build(home)) as client:
            result = await client.call_tool("overseer")
            assert not result.isError
            assert "Review the work." in answer(result)

    anyio.run(exercise)
    assert not path.exists()


def test_guardian_rename_rechecks_an_owner_title_before_replacing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    session = SessionStore(tmp_path).create_session("river", "codex", "account-a", tmp_path)
    fsync = os.fsync

    def owner_renames(fd: int) -> None:
        monkeypatch.setattr(os, "fsync", fsync)
        fsync(fd)
        SessionStore(tmp_path).rename_session(session.id, "Owner title")

    monkeypatch.setattr(os, "fsync", owner_renames)
    with pytest.raises(ValueError, match="The owner set this title"):
        SessionStore(tmp_path).rename_session(session.id, "Guardian title", by_owner=False)
    saved = SessionStore(tmp_path).read(session.id)
    assert saved.title == "Owner title"
    assert saved.title_by_owner


def test_rename_retries_a_busy_replace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    session = SessionStore(tmp_path).create_session("river", "codex", "account-a", tmp_path)
    replace = Path.replace

    def busy_once(_source: Path, _target: Path) -> Path:
        monkeypatch.setattr(Path, "replace", replace)
        raise PermissionError("file is busy")

    monkeypatch.setattr(Path, "replace", busy_once)
    SessionStore(tmp_path).rename_session(session.id, "Owner title")
    assert SessionStore(tmp_path).read(session.id).title == "Owner title"


def test_two_conversations_can_call_and_refresh_activity_together(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    session = store.create_session("river", "codex", "codex-a", tmp_path)
    second = store.create_conversation(session.id, "claude", "claude-a", tmp_path)
    old = (datetime.now(UTC) - timedelta(hours=3)).timestamp()
    launches = []
    for index, conversation in enumerate((session.conversations[0], second)):
        identifier = f"{index:032x}"
        publish_launch(
            tmp_path,
            GuardianLaunch(conversation.tool, conversation.account, identifier, guardian=session.guardian, repo=tmp_path, session_id=session.id, conversation_id=conversation.id),
        )
        launch = read_guardian_launch(tmp_path, identifier)
        assert launch is not None
        assert launch.account == conversation.account
        launches.append(launch)
        os.utime(store.sessions_folder() / session.id / "conversations" / f"{conversation.id}.json", (old, old))

    barrier = Barrier(2)

    def call(launch: GuardianLaunch) -> GuardianLaunch | None:
        barrier.wait(timeout=5)
        return GuardianCaller(SessionStore(tmp_path), {LAUNCH_ID: launch.launch_id}).find(launch.call_id)

    with ThreadPoolExecutor(max_workers=2) as executor:
        assert list(executor.map(call, launches)) == launches
    for launch in launches:
        record = SessionStore(tmp_path).sessions_folder() / launch.session_id / "conversations" / f"{launch.conversation_id}.json"
        assert record.stat().st_mtime > old
        assert "last_used" not in json.loads(record.read_bytes())


def test_overseer_attaches_and_renames_only_its_live_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    folder = tmp_path / "work"
    folder.mkdir()
    seed_guardian(home, "river", "Review the work.")
    seed_guardian(home, "stone", "Run the checks.")
    own = SessionStore(home).create_session("river", "codex", "account-a", folder)
    other = SessionStore(home).create_session("stone", "codex", "account-a", folder)
    broken = SessionStore(home).create_session("stone", "codex", "account-a", folder)
    (SessionStore(home).sessions_folder() / broken.id / "session.json").write_text("{", encoding="utf-8")
    (home / ".legion/guardians/stone/guardian.json").write_text("{", encoding="utf-8")
    note = "Deploy image cafe-0123456789abcdef0123456789abcdef only."
    GuardianStore(home).guardian_notes("river").write_text(note, encoding="utf-8")
    current, old, peer = ("a" * 32, "b" * 32, "c" * 32)
    for identifier, session in ((current, own), (old, own), (peer, other)):
        publish_launch(
            home,
            GuardianLaunch(
                session.conversations[0].tool,
                session.conversations[0].account,
                identifier,
                guardian=session.guardian,
                repo=folder,
                session_id=session.id,
                conversation_id=session.conversations[0].id,
            ),
        )

    async def exercise() -> None:
        async with create_connected_server_and_client_session(build(home)) as client:
            outside = await client.call_tool("overseer")
            assert not outside.isError
            assert own.id in answer(outside)
            assert other.id in answer(outside)
            assert "river" in answer(outside)
            assert "developer" in answer(outside)
            assert "river · no work yet · active just now" in answer(outside)
            assert "stone/guardian.json is unreadable" in answer(outside).replace("\\", "/")
            assert f"session {broken.id} record is unreadable" in answer(outside)
            assert "Run `legion`" in answer(outside)

            monkeypatch.setenv("LEGION_LAUNCH_ID", current)
            attached = await client.call_tool("overseer", {"path": str(folder)})
            assert not attached.isError
            start = answer(attached).splitlines()[0]
            call_id = start.split("`")[1]
            assert call_id.startswith(f"{own.id}-")
            assert "Review the work." in answer(attached)
            assert note in answer(attached)
            assert "No handoff saved for this session." in answer(attached)
            assert '"tags": {"handoff.md": "none"}' in answer(attached)
            assert attached.structuredContent is None
            assert call_id in mode_text({"LEGION_HOME": str(home), "LEGION_LAUNCH_ID": current})
            assert call_id not in answer(outside)
            assert call_id not in launch_path(home, current).read_text(encoding="utf-8")
            assert call_id not in answer(await client.call_tool("context"))
            current_launch = read_guardian_launch(home, current)
            assert current_launch is not None
            assert Reads(SessionStore(home), current_launch).path.is_dir()

            same = await client.call_tool("overseer", {"session": call_id})
            assert not same.isError
            assert call_id in answer(same)
            empty = await client.call_tool("overseer", {"session": ""})
            assert not empty.isError
            assert answer(empty) == answer(same)
            retry = "Error executing tool overseer: This call ID is not for this launch. Call `overseer({})` to attach to this chat's own session."
            for identifier in (old, peer):
                foreign = read_guardian_launch(home, identifier)
                assert foreign is not None
                denied = await client.call_tool("overseer", {"session": foreign.call_id})
                assert denied.isError
                assert answer(denied) == retry
            short = await client.call_tool("overseer", {"session": own.id})
            assert short.isError
            assert answer(short) == retry
            hook_env = {"LEGION_HOME": str(home), "LEGION_LAUNCH_ID": current}
            event = {"hook_event_name": "SessionStart", "source": "startup"}
            assert call_id in mode_text(hook_env, event | {"session_id": "fixture-thread"})
            assert mode_text(hook_env, event | {"session_id": "nested-thread"}) == ""
            assert answer(await client.call_tool("overseer")) == answer(same)

            invalid = await client.call_tool("overseer", {"session": [call_id]})
            assert invalid.isError
            assert call_id not in answer(invalid)
            assert (await client.call_tool("overseer", {"session": "", "title": "Review"})).isError
            rejected_title = await client.call_tool("overseer", {"session": call_id, "title": f"Notes for {call_id}"})
            assert rejected_title.isError
            assert call_id not in answer(rejected_title)
            renamed = await client.call_tool("overseer", {"session": call_id, "title": "Review"})
            assert not renamed.isError
            assert "Review" in answer(renamed)
            assert SessionStore(home).read(own.id).title == "Review"
            assert SessionStore(home).read(other.id).title is None
            SessionStore(home).rename_session(own.id, "Owner’s title")
            protected = await client.call_tool("overseer", {"session": call_id, "title": "Another title"})
            assert protected.isError
            assert "owner" in answer(protected)
            assert SessionStore(home).read(own.id).title == "Owner’s title"

            monkeypatch.delenv("LEGION_LAUNCH_ID")
            empty_outside = await client.call_tool("overseer", {"session": ""})
            assert not empty_outside.isError
            assert "Recent sessions" in answer(empty_outside)
            for requested in (call_id, "bad-id"):
                denied = await client.call_tool("overseer", {"session": requested})
                assert denied.isError
                assert call_id not in answer(denied)

            monkeypatch.setenv("LEGION_TASK", "brief.md")
            denied = await client.call_tool("overseer", {"session": [call_id]})
            assert denied.isError
            assert answer(denied) == "Legion members do not use MCP tools"

    anyio.run(exercise)


def test_session_handoff_uses_own_call_id_and_pages(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    seed_guardian(home, "river", "Review the work.")
    own = SessionStore(home).create_session("river", "codex", "account-a", tmp_path)
    peer = SessionStore(home).create_session("river", "codex", "account-b", tmp_path)
    elsewhere = SessionStore(home).create_session("stone", "codex", "account-c", tmp_path)
    identifier, peer_launch = "d" * 32, "e" * 32
    publish_launch(
        home,
        GuardianLaunch(own.conversations[0].tool, own.conversations[0].account, identifier, guardian=own.guardian, repo=tmp_path, session_id=own.id, conversation_id=own.conversations[0].id),
    )
    publish_launch(
        home,
        GuardianLaunch(peer.conversations[0].tool, peer.conversations[0].account, peer_launch, guardian=peer.guardian, repo=tmp_path, session_id=peer.id, conversation_id=peer.conversations[0].id),
    )
    launch = read_guardian_launch(home, identifier)
    foreign = read_guardian_launch(home, peer_launch)
    assert launch is not None
    assert foreign is not None
    monkeypatch.setenv("LEGION_LAUNCH_ID", identifier)
    place = find_place(tmp_path, home)
    own_handoff = SessionStore(home).sessions_folder() / own.id / "handoff.md"

    async def exercise() -> None:
        async with create_connected_server_and_client_session(build(home)) as client:
            attached = await client.call_tool("overseer")
            assert not attached.isError
            assert '{"tags": {"handoff.md": "none"}}' in answer(attached)
            assert required_reads(Stores(home), launch, []) == []
            part = "## Now\nChecking receipts.\n\n## Evidence\n" + "One row of evidence.\n" * 110
            saved = await client.call_tool("overseer", {"session": launch.call_id, "handoff": part, "tags": {"handoff.md": "none"}, "max_tokens": 1})
            assert not saved.isError
            saved_tags = json.loads(answer(saved).splitlines()[1])["tags"]
            assert saved_tags == {"handoff.md": text_tag(part)}
            assert answer(saved).splitlines()[2] == "Needs you: 0 lines on the dashboard."
            needing = part + "## Needs you\n- Merge it\n"
            answered = await client.call_tool("overseer", {"session": launch.call_id, "handoff": needing, "tags": saved_tags})
            assert answer(answered).splitlines()[2] == "Needs you: 1 line on the dashboard."
            back = await client.call_tool("overseer", {"session": launch.call_id, "handoff": part, "tags": json.loads(answer(answered).splitlines()[1])["tags"]})
            assert json.loads(answer(back).splitlines()[1])["tags"] == saved_tags
            base = answer(await client.call_tool("context", {"max_tokens": 0}))
            assert "Checking receipts." in base
            assert "## Evidence" not in base
            assert saved_tags["handoff.md"] not in base
            missing_tag = await client.call_tool("overseer", {"session": launch.call_id, "handoff": part})
            assert missing_tag.isError
            assert "read handoff.md first" in answer(missing_tag)
            stale = await client.call_tool("overseer", {"session": launch.call_id, "handoff": "## Now\nOther work.", "tags": {"handoff.md": "none"}})
            assert stale.isError
            assert f'read handoff.md first. Call `context({{"handoff_session": "{own.id}"}})`.' in answer(stale)
            assert own_handoff.read_bytes() == part.encode("utf-8")
            assert not (await client.call_tool("context", {"path": str(tmp_path)})).isError
            assert required_reads(Stores(home), launch, [place]) == []

            for invalid, reason in (
                ("", "Begin the handoff"),
                ("## Work\nNo Now", "Begin the handoff"),
                ("## Now\n" + "é" * 509, "Shorten the `## Now` section"),
                ("## Now\n```text\n## Evidence\nHidden heading.", "Close the code fence"),
                ("## Now\n```inline `code`\n```\n## Evidence\nHidden heading.", "Close the code fence"),
                (f"## Now\nReview.\n## Evidence\n{launch.call_id}", "Remove any call IDs"),
            ):
                denied = await client.call_tool("overseer", {"session": launch.call_id, "handoff": invalid, "tags": saved_tags})
                assert denied.isError
                assert reason in answer(denied)
                assert launch.call_id not in answer(denied)
            for session in ("", peer.id, foreign.call_id):
                denied = await client.call_tool("overseer", {"session": session, "handoff": "## Now\nOther work."})
                assert denied.isError
            assert not (SessionStore(home).sessions_folder() / peer.id / "handoff.md").exists()
            assert own_handoff.read_bytes() == part.encode("utf-8")
            assert (await client.call_tool("context", {"handoff_session": elsewhere.id})).isError
            assert (await client.call_tool("context", {"handoff_session": own.id, "path": str(tmp_path)})).isError
            invalid_id = await client.call_tool("context", {"session": [launch.call_id]})
            assert invalid_id.isError
            assert launch.call_id not in answer(invalid_id)

            SessionStore(home).save_handoff(peer.id, part, tags=SessionStore(home).read_handoff(peer.id).tags)
            args = {"handoff_session": peer.id, "max_tokens": 1}
            opened = await client.call_tool("context", args)
            first = (opened.structuredContent or {})["result"]
            assert first["pages"] == 2
            heading = f"Handoff of session {peer.id}, for information. It is not work for this session.\n\n"
            SessionStore(home).save_handoff(peer.id, "## Now\nNew peer work.", tags=SessionStore(home).read_handoff(peer.id).tags)
            assert own_handoff.read_bytes() == part.encode("utf-8")
            assert required_reads(Stores(home), launch, [place]) == []
            continued = await client.call_tool("context", {**args, "page": 2, "tag": first["tag"]})
            second = (continued.structuredContent or {})["result"]
            assert first["text"] + second["text"] == heading + part
            assert second["next"] == ""
            reread = await client.call_tool("context", {"handoff_session": own.id, "max_tokens": 0})
            tags_line, text = answer(reread).split("\n\n", 1)
            assert text == part
            assert json.loads(tags_line)["tags"] == saved_tags
            joined = text + "Other work.\n"
            retried = await client.call_tool("overseer", {"session": launch.call_id, "handoff": joined, "tags": saved_tags})
            assert not retried.isError
            assert own_handoff.read_bytes() == joined.encode("utf-8")
            for damaged in (b"## Now\n\xff", b"## Draft\nKeep this.", b"## Now\n\n## Evidence\n" + b"x" * (1024 * 1024 + 1)):
                own_handoff.write_bytes(damaged)
                full = await client.call_tool("context", {"handoff_session": own.id, "max_tokens": 0})
                tags_line, repair, text = answer(full).split("\n\n", 2)
                assert "damaged handoff" in repair
                assert text == damaged[: 1024 * 1024 + 1].decode("utf-8", errors="replace")
                repaired = await client.call_tool("overseer", {"session": launch.call_id, "handoff": joined, **json.loads(tags_line)})
                assert not repaired.isError
                assert own_handoff.read_bytes() == joined.encode("utf-8")
            monkeypatch.setenv("LEGION_ROLE", "member")
            assert (await client.call_tool("overseer", {"session": launch.call_id, "handoff": part})).isError
            assert (await client.call_tool("context", args)).isError

    anyio.run(exercise)


def test_handoff_base_bounds_peer_text_and_survives_damage(tmp_path: Path) -> None:
    home = tmp_path / "home"
    seed_guardian(home, "river", "Review the work.")
    own = SessionStore(home).create_session("river", "codex", "account-a", tmp_path)
    peers = [SessionStore(home).create_session("river", "codex", f"account-{i}", tmp_path) for i in range(6)]
    # Sessions created together can share one clock tick.
    for i, peer in enumerate(peers):
        SessionStore(home).rename_session(peer.id, f"Review {i}")
        modified = (datetime.now(UTC) - timedelta(seconds=30 - i)).timestamp()
        os.utime(SessionStore(home).sessions_folder() / peer.id / "conversations" / f"{peer.conversations[0].id}.json", (modified, modified))
        SessionStore(home).save_handoff(peer.id, "## Now\n<note> Work\n\nAnother line " + "x" * 200 + "\n## Evidence\nFull evidence", tags=SessionStore(home).read_handoff(peer.id).tags)
    identifier, peer_launch = "d" * 32, "e" * 32
    for launch_id, session in ((identifier, own), (peer_launch, peers[-1])):
        publish_launch(
            home,
            GuardianLaunch(
                session.conversations[0].tool,
                session.conversations[0].account,
                launch_id,
                guardian=session.guardian,
                repo=tmp_path,
                session_id=session.id,
                conversation_id=session.conversations[0].id,
            ),
        )
    launch = read_guardian_launch(home, identifier)
    assert launch is not None
    handoff = SessionStore(home).sessions_folder() / own.id / "handoff.md"
    handoff.write_bytes(b"")
    base = overseer_pack(Stores(home), launch)
    assert "This session's handoff is empty." in base.text
    lines = [line.strip() for line in base.text.splitlines() if line.startswith("    ") and " · Review " in line]
    assert [line.split()[0] for line in lines] == [peer.id for peer in reversed(peers[1:])]
    assert lines[0].startswith(f"{peers[-1].id} · Review 5 · active just now · <note> Work Another line ")
    assert all(line.endswith("…") and len(line.split(" · ")[-1]) == 120 for line in lines)
    assert "Full evidence" not in base.text
    handoff.write_bytes(b"\xff")
    (SessionStore(home).sessions_folder() / peers[-1].id / "handoff.md").write_bytes(b"\xff")
    damaged = overseer_pack(Stores(home), launch)
    assert f"Session {own.id} has a damaged handoff at {handoff}" in damaged.text
    assert "Restore a regular UTF-8 file" in damaged.text
    assert f"{peers[-1].id} · Review 5 · active just now · Damaged handoff. That session can repair it." in damaged.text
    assert damaged.read_tag == base.read_tag
    assert not damaged.unreadable
    exact = "## Now\n" + "é" * 508 + "\n"
    SessionStore(home).save_handoff(own.id, exact + "## Evidence\nFull own evidence.", tags=SessionStore(home).read_handoff(own.id).tags)
    repaired = overseer_pack(Stores(home), launch)
    assert "é" * 508 in repaired.text
    assert "Full own evidence." not in repaired.text
    assert repaired.read_tag == base.read_tag


def test_handoff_write_refuses_a_linked_file(tmp_path: Path) -> None:
    home = tmp_path / "home"
    own = SessionStore(home).create_session("river", "codex", "account-a", tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    path = SessionStore(home).sessions_folder() / own.id / "handoff.md"
    tags = SessionStore(home).read_handoff(own.id).tags
    make_link(path, outside)
    assert SessionStore(home).read_handoff(own.id).state == "damaged"
    with pytest.raises(ValueError, match="free of links"):
        SessionStore(home).save_handoff(own.id, "## Now\nReview.", tags=tags)
    assert list(outside.iterdir()) == []


def test_handoff_limits_the_whole_part_in_utf8_bytes(tmp_path: Path) -> None:
    home = tmp_path / "home"
    own = SessionStore(home).create_session("river", "codex", "account-a", tmp_path)
    header = "## Now\r\n~~~text\r\n## A fenced heading\r\n~~~\r\n## Evidence\r\n"
    part = header + "é" * ((1024 * 1024 - len(header)) // 2) + "a" * (len(header) % 2)
    SessionStore(home).save_handoff(own.id, part, tags=SessionStore(home).read_handoff(own.id).tags)
    saved = SessionStore(home).read_handoff(own.id)
    assert saved.text == part
    assert saved.now == "~~~text\r\n## A fenced heading\r\n~~~"

    oversized = part + "x"
    with pytest.raises(ValueError, match="Shorten the whole handoff to at most 1 MiB"):
        SessionStore(home).save_handoff(own.id, oversized, tags=SessionStore(home).read_handoff(own.id).tags)
    assert saved.path.read_bytes() == part.encode()

    saved.path.write_bytes(oversized.encode())
    refused = SessionStore(home).read_handoff(own.id)
    assert refused.state == "damaged"
    assert refused.text == oversized
    assert "Shorten the whole handoff to at most 1 MiB" in refused.message
    SessionStore(home).save_handoff(own.id, part, tags=SessionStore(home).read_handoff(own.id).tags)
    assert SessionStore(home).read_handoff(own.id).text == part


@pytest.mark.parametrize("keeps_failing", [False, True])
def test_handoff_retries_file_sharing_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, keeps_failing: bool) -> None:
    home = tmp_path / "home"
    own = SessionStore(home).create_session("river", "codex", "account-a", tmp_path)
    store = SessionStore(home)
    saved = store.save_handoff(own.id, "## Now\nFirst save.", tags=store.read_handoff(own.id).tags)
    path = SessionStore(home).sessions_folder() / own.id / "handoff.md"
    original_open = Path.open
    original_replace = Path.replace
    reads = saves = 0

    def busy_open(self: Path, mode: str = "r", buffering: int = -1, encoding: str | None = None, errors: str | None = None, newline: str | None = None) -> IO[Any]:
        nonlocal reads
        if self == path:
            reads += 1
            if reads == 1 or keeps_failing:
                raise PermissionError("File is in use.")
        return original_open(self, mode, buffering, encoding, errors, newline)

    def busy_replace(self: Path, target: Path) -> Path:
        nonlocal saves
        if target == path:
            saves += 1
            if saves == 1 or keeps_failing:
                raise PermissionError("File is in use.")
        return original_replace(self, target)

    monkeypatch.setattr(Path, "open", busy_open)
    monkeypatch.setattr(Path, "replace", busy_replace)

    before = SessionStore(home).read_handoff(own.id)
    if keeps_failing:
        assert before.state == "unreadable"
        assert "Retry the read" in before.message
        monkeypatch.setattr(Path, "open", original_open)
        with pytest.raises(ValueError, match="Retry the save"):
            store.save_handoff(own.id, "## Now\nSecond save.", tags=saved)
        with original_open(path, "rb") as stream:
            assert stream.read() == b"## Now\nFirst save."
    else:
        assert before.state == "ok"
        assert before.text == "## Now\nFirst save."
        assert reads == 2
        store.save_handoff(own.id, "## Now\nSecond save.", tags=saved)
        assert saves == 2
        assert SessionStore(home).read_handoff(own.id).text == "## Now\nSecond save."
    assert list(path.parent.glob(".handoff.md.*.tmp")) == []


def test_overseer_names_unreadable_note_and_keeps_writes_locked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".legion").mkdir()
    home = tmp_path / "home"
    seed_guardian(home, "river", "Review the work.")
    own = SessionStore(home).create_session("river", "claude", "account-a", tmp_path)
    identifier = "d" * 32
    publish_launch(
        home,
        GuardianLaunch(
            own.conversations[0].tool,
            own.conversations[0].account,
            identifier,
            guardian=own.guardian,
            repo=tmp_path,
            session_id=own.id,
            conversation_id=own.conversations[0].id,
        ),
    )
    monkeypatch.setenv("LEGION_LAUNCH_ID", identifier)
    note = GuardianStore(home).guardian_notes("river")
    note.write_bytes(b"\xff")
    repair = f"`{note}` is not UTF-8. Save it as UTF-8."
    launch = read_guardian_launch(home, identifier)
    assert launch is not None
    reads = Reads(SessionStore(home), launch)

    async def exercise() -> None:
        async with create_connected_server_and_client_session(build(home)) as client:
            result = await client.call_tool("overseer")
            assert not result.isError
            assert repair in answer(result)
            assert not reads.path.exists()
            write = await client.call_tool("context_write", {"action": "add", "scope": "global", "text": "Keep the checks short."})
            assert write.isError
            assert repair in answer(write)
            request = {
                "id": "fixture-work",
                "repo": str(tmp_path),
                "worktree": str(tmp_path),
                "account": "account-a",
                "brief": str(tmp_path / "brief.md"),
                "report": str(tmp_path / "report.md"),
                "task": "Review the work",
                "intent": "Check dispatch admission",
                "kind": "check",
            }
            dispatch = await client.call_tool("dispatch", {"action": "start", "request": request})
            assert dispatch.isError
            assert repair in answer(dispatch)
            note.write_text("Keep owner notes.", encoding="utf-8")
            assert not (await client.call_tool("context")).isError
            assert reads.current("", overseer_pack(Stores(home), launch).read_tag)

    anyio.run(exercise)


def test_overseer_pages_finish_through_context(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    seed_guardian(home, "river", "Review the work.")
    own = SessionStore(home).create_session("river", "claude", "account-a", tmp_path)
    peer = SessionStore(home).create_session("river", "claude", "account-b", tmp_path)
    SessionStore(home).save_handoff(peer.id, "## Now\nEarlier peer work.", tags=SessionStore(home).read_handoff(peer.id).tags)
    identifier = "d" * 32
    publish_launch(
        home,
        GuardianLaunch(own.conversations[0].tool, own.conversations[0].account, identifier, guardian=own.guardian, repo=tmp_path, session_id=own.id, conversation_id=own.conversations[0].id),
    )
    monkeypatch.setenv("LEGION_LAUNCH_ID", identifier)
    GuardianStore(home).guardian_notes("river").write_text("Owner note.\n" * 4300, encoding="utf-8")
    launch = read_guardian_launch(home, identifier)
    assert launch is not None
    reads = Reads(SessionStore(home), launch)

    async def exercise() -> None:
        async with create_connected_server_and_client_session(build(home)) as client:
            first = await client.call_tool("overseer", {"max_tokens": 8000})
            assert not first.isError
            assert not reads.path.exists()
            text = answer(first)
            call_id = text.splitlines()[0].split("`")[1]
            page = json.loads(text.split("`context(", 1)[1].split(")`", 1)[0])
            assert page["page"] == 2
            SessionStore(home).save_handoff(peer.id, "## Now\nLater peer work.", tags=SessionStore(home).read_handoff(peer.id).tags)
            seed_guardian(home, "stone", "A new optional Guardian.")
            config = settings_path(home)
            config.parent.mkdir(parents=True, exist_ok=True)
            config.write_text('{"knowledgeEnabled": true}', encoding="utf-8")
            (home / ".legion/knowledge").mkdir()
            while page:
                result = await client.call_tool("context", page)
                assert not result.isError
                assert call_id not in answer(result)
                text += answer(result)
                data = result.structuredContent
                assert data is not None
                next_page = data["result"]["next"]
                if next_page:
                    assert not reads.path.exists()
                    page["page"] += 1
                else:
                    assert "Legion context is " in answer(result)
                    break
            assert reads.current("", overseer_pack(Stores(home), launch).read_tag)
            assert "Earlier peer work." in text
            assert "Later peer work." not in text
            assert "A new optional Guardian." not in text
            assert "Knowledge hub index:" not in text

            full = answer(await client.call_tool("context", {"max_tokens": 0}))
            assert "Later peer work." in full
            assert "stone" in full
            assert "Knowledge hub index:" in full

            opened = await client.call_tool("context", {"max_tokens": 8000})
            snapshot = (opened.structuredContent or {})["result"]
            GuardianStore(home).guardian_notes("river").write_text("Changed required note.\n" * 4300, encoding="utf-8")
            restarted = await client.call_tool("context", {"max_tokens": 8000, "page": 2, "tag": snapshot["tag"]})
            assert restarted.isError
            assert "read again from page 1" in answer(restarted)

    anyio.run(exercise)
