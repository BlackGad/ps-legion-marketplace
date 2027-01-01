import asyncio
import json
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from threading import Barrier, Event

import httpx
import pytest
import test_post_door
from cli_runner import run
from app_fakes import make_link
from fastapi import FastAPI
from fastapi.testclient import TestClient
from launch_fakes import fixture_caller, read_contexts, register_launch
from legion.core._home import settings_path
from legion.core._launch_record import LAUNCH_ID, launch_path, read_guardian_launch
from legion.core._place import Place, find_place
from legion.host._health import Health
from legion.host._service_folder import ServiceFolder
from legion.host._service_state import ServiceState
from legion.mcp import _context_mail
from legion.mcp._context_view import read_context
from legion.services.context._context import context_call, overseer_pack, required_reads
from legion.services.context._pack import build_place_pack
from legion.services.guardians._guardian import Guardian
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.repository._repository import RepositoryError
from legion.services.sessions._reads import Reads
from legion.services.sessions._session_store import SessionStore
from legion.services.status._remember import MemoryScope, remember
from legion.services.stores import Stores
from post_fixtures import caller, mailbox
from pydantic import SecretStr
from waiting import eventually

pytest_plugins = ["status_parity"]

app = test_post_door.app
notices = test_post_door.notices
state = test_post_door.state


@pytest.mark.parametrize(
    ("tool", "source", "reference", "pointer"),
    [
        ("claude", "CLAUDE.md", "@rules.md", True),
        ("copilot", "AGENTS.md", "@rules.md", True),
        ("codex", "AGENTS.md", "@rules.md", False),
        ("codex", "AGENTS.md", "", True),
    ],
)
def test_place_context_only_uses_confirmed_imports(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, source: str, reference: str, pointer: bool) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    home, repo = tmp_path / "home", tmp_path / "repo"
    workflow = repo / ".legion/configuration/workflow.md"
    workflow.parent.mkdir(parents=True)
    rules = "rules.md" if reference else source
    workflow.write_text(f"- Rules file: `{rules}`\n", encoding="utf-8")
    (repo / source).write_text(reference, encoding="utf-8")
    (repo / rules).write_text("Use the repository checks.", encoding="utf-8")
    launch = read_guardian_launch(home, register_launch(home, tool, repo=repo, session=True))
    assert launch is not None

    answer = overseer_pack(Stores(home), launch, find_place(repo, home)).text
    assert ("Open it directly" in answer) == pointer
    assert ("Use the repository checks." in answer) != pointer


@pytest.mark.parametrize("problem", ["link", "encoding", "directory"])
def test_rules_read_failure_gives_a_fix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, problem: str) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    home, repo = tmp_path / "home", tmp_path / "repo"
    workflow = repo / ".legion/configuration/workflow.md"
    workflow.parent.mkdir(parents=True)
    folder = repo / "rules"
    rules = folder / "project.md"
    workflow.write_text("- Rules file: `rules/project.md`\n", encoding="utf-8")
    if problem == "link":
        real = repo / "real"
        real.mkdir()
        (real / rules.name).write_text("Use the repository checks.", encoding="utf-8")
        make_link(folder, real)
        expected = f"`{rules}` goes through a link. Use the real file: replace the link, or for a rules file name the real one in `workflow.md`."
    elif problem == "encoding":
        folder.mkdir()
        rules.write_text("Use the repository checks.", encoding="utf-16")
        expected = f"`{rules}` is not UTF-8. Save it as UTF-8."
    else:
        rules.mkdir(parents=True)
        expected = f"Legion cannot read `{rules}`. Repair it before continuing."
    launch = read_guardian_launch(home, register_launch(home, repo=repo, session=True))
    assert launch is not None
    place = find_place(repo, home)
    assert expected in overseer_pack(Stores(home), launch, place).text
    with pytest.raises(ValueError) as error:
        required_reads(Stores(home), launch, [place])
    assert str(error.value) == expected


def test_parallel_context_reads_keep_every_entry(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    launch = read_guardian_launch(home, register_launch(home, repo=home, session=True))
    assert launch is not None
    keys = ["", "shop", "blog"]
    start = Barrier(len(keys))

    def record(key: str) -> None:
        reads = Reads(SessionStore(home), launch)
        for _ in range(12):
            generation = reads.generation
            start.wait(timeout=10)
            reads.record(key, key, generation)

    with ThreadPoolExecutor(max_workers=len(keys)) as pool:
        list(pool.map(record, keys))
    reads = Reads(SessionStore(home), launch)
    assert all(reads.current(key, key) for key in keys)
    generation = reads.generation
    reads.reset()
    reads.record("", "", generation)
    assert not any(reads.current(key, key) for key in keys)
    assert reads.places() == []
    reads.reset()
    assert not (reads.path / generation).exists()


@pytest.mark.parametrize("problem", ["unreadable", "generation", "linked"])
def test_context_read_record_is_replaced_only_at_a_real_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, problem: str) -> None:
    launch = read_guardian_launch(tmp_path, register_launch(tmp_path, session=True))
    assert launch is not None
    reads = Reads(SessionStore(tmp_path), launch)
    generation = reads.generation
    reads.record("shop", "before", generation)
    [entry] = (reads.path / generation).glob("*.json")
    if problem == "linked":
        outside = tmp_path / "outside"
        outside.mkdir()
        entry.rename(outside / entry.name)
        entry.parent.rmdir()
        make_link(entry.parent, outside)
        with pytest.raises(ValueError, match="Repair the session reads path"):
            reads.current("shop", "before")
        assert (outside / entry.name).is_file()
    elif problem == "generation":
        (reads.path / "generation").write_bytes(b"broken")
        assert not reads.current("shop", "before")
        reads.record("shop", "after", reads.generation)
        assert reads.generation != generation
        assert reads.current("shop", "after")
        assert entry.is_file()
    else:
        real_read = Path.read_bytes

        def read(path: Path) -> bytes:
            if path == entry:
                raise OSError("unreadable fixture")
            return real_read(path)

        with monkeypatch.context() as patch:
            patch.setattr(Path, "read_bytes", read)
            assert not reads.current("shop", "before")
            reads.record("shop", "after", generation)
        assert reads.current("shop", "after")


def test_parallel_note_saves_recheck_after_replacement(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path.resolve()
    GuardianStore(home).create_guardian(Guardian("fixture-guardian", "River", ["developer"]), "Guardian profile")
    notes = settings_path(home).with_name("notes.md")
    notes.parent.mkdir()
    notes.write_text("Owner text.\n", encoding="utf-8")
    launches = [register_launch(home, repo=home, session=True) for _ in range(2)]
    for launch in launches:
        read_contexts(home, launch)

    second_verified = Event()
    first_replaced = Event()
    second_replaced = Event()
    replace = Path.replace

    def interleave(path: Path, target: Path) -> Path:
        if target != notes or second_replaced.is_set():
            return replace(path, target)
        # Both writers have passed their compare before either replaces the file.
        if "First note" in path.read_text(encoding="utf-8"):
            assert second_verified.wait(timeout=10)
            result = replace(path, target)
            first_replaced.set()
            assert second_replaced.wait(timeout=10)
            return result
        second_verified.set()
        assert first_replaced.wait(timeout=10)
        result = replace(path, target)
        second_replaced.set()
        return result

    monkeypatch.setattr(Path, "replace", interleave)
    with ThreadPoolExecutor(max_workers=2) as pool:
        stores = Stores(home)
        first = pool.submit(remember, home, stores, "First note", "global", read_guardian_launch(home, launches[0]))
        second = pool.submit(remember, home, stores, "Second note", "global", read_guardian_launch(home, launches[1]))
        assert first.result().status == second.result().status == "saved"
    saved = notes.read_text(encoding="utf-8")
    assert saved.count("Owner text.") == saved.count("First note") == saved.count("Second note") == 1


@pytest.mark.integration
def test_parallel_note_saves_merge_after_a_file_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    GuardianStore(home).create_guardian(Guardian("fixture-guardian", "River", ["developer"]), "Guardian profile")
    notes = settings_path(home).with_name("notes.md")
    notes.parent.mkdir()
    notes.touch()
    launches = [register_launch(home, repo=home, session=True) for _ in range(2)]

    worker = """
import os
import sys
from pathlib import Path
from legion.services.context._context import overseer_pack
from legion.core._launch_record import read_guardian_launch
from legion.services.sessions._reads import Reads
from legion.services.stores import Stores
from legion.services.status._remember import remember

home, ready = map(Path, sys.argv[1:3])
launch_id, note = sys.argv[3:]
launch = read_guardian_launch(home, launch_id)
stores = Stores(home)
reads = Reads(stores.sessions, launch)
reads.record("", overseer_pack(stores, launch).read_tag, reads.generation)
if note == "First note":
    sync = os.fsync
    def pause_at_first_write(fd):
        sync(fd)
        os.fsync = sync
        ready.touch()
        sys.stdin.read(1)
    os.fsync = pause_at_first_write
print(remember(home, stores, note, "global", launch).status)
"""
    ready = tmp_path / "note-staged"
    command = [sys.executable, "-c", worker, str(home), str(ready)]
    monkeypatch.setenv("LEGION_HOME", str(home))
    monkeypatch.delenv("LEGION_LAUNCH_ID", raising=False)
    with subprocess.Popen([*command, launches[0], "First note"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as first:
        try:
            eventually(ready.exists, "first note staged")
            second = subprocess.run([*command, launches[1], "Second note"], check=False, capture_output=True, text=True, timeout=120)
        finally:
            output, errors = first.communicate(input="x", timeout=15)
    assert second.returncode == 0, second.stderr
    assert first.returncode == 0, errors
    assert second.stdout == output == "saved\n"
    saved = notes.read_text(encoding="utf-8")
    assert saved.count("First note") == saved.count("Second note") == 1


@pytest.mark.parametrize("scope", ["global", "guardian", "knowledge"])
def test_notes_from_a_plain_folder_do_not_seal_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scope: MemoryScope) -> None:
    home = tmp_path / "home"
    plain = home / "plain"
    plain.mkdir(parents=True)
    profile = GuardianStore(home).create_guardian(Guardian("fixture-guardian", "River", ["developer"]), "Guardian profile")
    profile.with_name("notes.md").unlink()
    monkeypatch.setenv("PATH", str(plain))
    launch_id = register_launch(home, repo=plain, session=True)
    monkeypatch.setenv(LAUNCH_ID, launch_id)
    notes = settings_path(home).with_name("notes.md")
    notes.parent.mkdir(exist_ok=True)
    notes.touch()
    with pytest.raises(RepositoryError, match="Read current context"):
        remember(plain, Stores(home), "Use short replies", scope, fixture_caller(home))
    assert not (plain / ".legion").exists()
    read_contexts(home, launch_id)
    assert remember(plain, Stores(home), "Use short replies", scope, fixture_caller(home)).status == "saved"
    assert remember(plain, Stores(home), "Use plain words", scope, fixture_caller(home)).status == "saved"
    assert remember(plain, Stores(home), "Use short replies", scope, fixture_caller(home)).status == "skipped"
    assert not (plain / ".legion").exists()


def test_guardian_context_offers_setup_once_per_repository(tmp_path: Path) -> None:
    launch = read_guardian_launch(tmp_path, register_launch(tmp_path, repo=tmp_path, session=True))
    assert launch is not None

    answer = overseer_pack(Stores(tmp_path), launch).text
    assert answer.count("offer setup once per session for that repository") == 1
    assert "if the owner declines, continue without project memory" in answer


@pytest.mark.integration
def test_home_git_does_not_seal_a_plain_folder(tmp_path: Path) -> None:
    home = tmp_path / "home"
    plain = home / "plain"
    plain.mkdir(parents=True)
    (home / ".legion").mkdir()
    git = shutil.which("git")
    assert git is not None
    subprocess.run([git, "init", "--quiet", str(home)], check=True)
    assert find_place(plain, home) == Place(plain, plain)


def test_context_places_without_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    home = tmp_path / "home"
    (home / ".legion").mkdir(parents=True)
    first, second = tmp_path / "first", tmp_path / "second"
    for directory in (first, second):
        (directory / ".legion").mkdir(parents=True)
        (directory / "child").mkdir()
    unsealed = home / "plain"
    unsealed.mkdir()
    launch_id = register_launch(home, repo=first, session=True)
    launch = read_guardian_launch(home, launch_id)
    assert launch is not None
    read_contexts(home, launch_id)

    first_place = find_place(first / "child", home)
    second_place = find_place(second / "child", home)
    assert find_place(unsealed, home).main != home
    assert "There is no .legion here." in build_place_pack(home, Place(unsealed, unsealed)).text
    assert required_reads(Stores(home), launch, [first_place, second_place]) == [context_call(second)]


@pytest.mark.integration
def test_context_names_required_reads(parity_home: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = parity_home
    monkeypatch.setenv("LEGION_HOME", str(home))
    monkeypatch.setenv(LAUNCH_ID, register_launch(home, repo=repo, session=True))
    write = ["mcp", "context_write", "-p", "action", "add", "-p", "text", "Use short replies", "-p", "scope", "repo"]
    assert run(write) == 1
    message = json.loads(capsys.readouterr().out)["error"]["message"]
    assert "legion mcp context" in message
    assert str(repo).replace("\\", "\\\\") in message
    assert run(["mcp", "context"]) == 0
    capsys.readouterr()
    assert run(write) == 1
    message = json.loads(capsys.readouterr().out)["error"]["message"]
    assert message == f"Read current context with {context_call(repo)}. Follow next through every page."
    assert 'legion mcp context -p path "' in message
    assert run(["mcp", "context", "-p", "path", str(repo)]) == 0
    capsys.readouterr()
    assert run(write) == 0
    capsys.readouterr()
    assert run(write) == 0
    assert json.loads(capsys.readouterr().out)["data"]["status"] == "skipped"


@pytest.mark.integration
def test_context_points_to_imported_rules_and_refuses_unreadable_rules(parity_home: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = parity_home
    monkeypatch.setenv("LEGION_HOME", str(home))
    monkeypatch.setenv(LAUNCH_ID, register_launch(home, "claude", "claude-a", repo=repo, session=True))
    workflow = repo / ".legion/configuration/workflow.md"
    workflow.write_text("- Rules file: `AGENTS.md`\n", encoding="utf-8")
    rules = repo / "AGENTS.md"
    rules.write_text("Use the repository checks.", encoding="utf-8")
    (repo / "CLAUDE.md").write_text("@AGENTS.md\n", encoding="utf-8")
    plan = ["mcp", "context", "-p", "path", str(repo)]
    write = ["mcp", "context_write", "-p", "action", "add", "-p", "text", "Keep the checks"]

    assert run(["mcp", "context"]) == 0
    capsys.readouterr()
    assert run(plan) == 0
    answer = json.loads(capsys.readouterr().out)["data"]
    assert "Rules file: `AGENTS.md`" in answer
    assert "Use the repository checks." not in answer

    rules.write_bytes(b"\xff")
    assert run(plan) == 0
    assert "AGENTS.md (unreadable)" in json.loads(capsys.readouterr().out)["data"]
    assert run(write) == 1
    message = json.loads(capsys.readouterr().out)["error"]["message"]
    assert str(rules) in message
    assert "legion mcp context" not in message
    rules.write_text("Run every repository check.", encoding="utf-8")
    assert run(write) == 1
    assert context_call(repo) in json.loads(capsys.readouterr().out)["error"]["message"]
    assert run(plan) == 0
    capsys.readouterr()
    assert run(write) == 0


@pytest.mark.integration
def test_linked_worktree_context_uses_main_private_notes_and_local_rules(parity_home: tuple[Path, Path], capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    repo, home = parity_home
    git = shutil.which("git")
    assert git is not None
    subprocess.run([git, "-C", str(repo), "rm", "--cached", "-r", "--", ".legion"], check=True, capture_output=True)
    subprocess.run([git, "-C", str(repo), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "--allow-empty", "-qm", "Fixture"], check=True)
    workflow = repo / ".legion/configuration/workflow.md"
    workflow.parent.mkdir(parents=True, exist_ok=True)
    (repo / ".legion/.git").mkdir(exist_ok=True)
    workflow.write_text("Private choice.\n- Rules file: `AGENTS.md`\n", encoding="utf-8")
    tree = repo.parent / "worktree"
    subprocess.run([git, "-C", str(repo), "worktree", "add", "--quiet", "--detach", str(tree)], check=True)
    deep = tree / "subfolder"
    deep.mkdir()
    (tree / "AGENTS.md").write_text("Rules in this worktree.", encoding="utf-8")
    place = find_place(deep, home)
    assert place.main == repo
    assert place.worktree == tree
    monkeypatch.setenv("LEGION_HOME", str(home))
    monkeypatch.setenv(LAUNCH_ID, register_launch(home, repo=repo, session=True))
    assert run(["mcp", "context", "-p", "path", str(deep)]) == 0
    answer = json.loads(capsys.readouterr().out)["data"]
    assert "Private choice." in answer
    assert "Rules in this worktree." in answer


@pytest.mark.integration
def test_context_read_and_write_for_this_guardian(parity_home: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = parity_home
    monkeypatch.setenv("LEGION_HOME", str(home))
    launch = register_launch(home, "codex", "codex-a", repo=repo, session=True)
    peer = register_launch(home, "claude", "claude-a", repo=repo, guardian="peer-guardian", session=True)
    profile = GuardianStore(home).create_guardian(Guardian("fixture-guardian", "River", ["developer"]), "My profile")
    GuardianStore(home).create_guardian(Guardian("peer-guardian", "Stone", ["reviewer"]), "Peer profile")
    monkeypatch.setenv(LAUNCH_ID, launch)
    notes = settings_path(home).with_name("notes.md")
    notes.write_text("Owner example café.\n" * 150, encoding="utf-8")

    def answer(args: list[str], code: int = 0) -> dict:
        actual = run(args)
        result = json.loads(capsys.readouterr().out)
        assert actual == code, result
        return result

    whole = answer(["mcp", "context"])["data"]
    assert "Guardian launch: codex/codex-a." in whole
    assert "Owner example café." in whole
    read = ["--home", str(home), "mcp", "context", "-p", "max_tokens", "1000"]
    first = answer(read)["data"]

    def continuation(number: int) -> list[str]:
        return [*read, "-p", "page", str(number), "-p", "tag", first["tag"]]

    monkeypatch.setenv(LAUNCH_ID, peer)
    assert "peer-guardian" in answer(["mcp", "context"])["data"]
    assert "read again from page 1" in answer(continuation(2), 1)["error"]["message"]
    monkeypatch.delenv(LAUNCH_ID)
    assert "no Guardian launch" in answer(continuation(2), 1)["error"]["message"]
    assert "no Guardian launch" in answer(["mcp", "context"], 1)["error"]["message"]
    monkeypatch.setenv(LAUNCH_ID, launch)

    assert whole == first["text"] + "".join(answer(continuation(i))["data"]["text"] for i in range(2, first["pages"] + 1))
    write = ["mcp", "context_write", "-p", "action", "add", "-p", "text", "Use short replies", "-p", "scope", "global"]
    assert answer(write)["data"] == {"status": "saved", "scope": "global", "path": str(notes)}
    assert answer(["--home", str(home), *write, "-p", "repo", str(repo)])["data"]["status"] == "skipped"
    with monkeypatch.context() as other:
        other.setenv(LAUNCH_ID, peer)
        assert context_call() in answer(write, 1)["error"]["message"]
    assert notes.read_text(encoding="utf-8").count("Use short replies") == 1
    assert "Use short replies" in answer(["mcp", "context"])["data"]
    with monkeypatch.context() as outside:
        outside.chdir(home)
        assert "Use short replies" in answer(["mcp", "context"])["data"]
    own = ["mcp", "context_write", "-p", "action", "add", "-p", "text", "Keep this Guardian's notes local", "-p", "scope", "guardian"]
    guardian_notes = profile.with_name("notes.md")
    assert answer(own)["data"] == {"status": "saved", "scope": "guardian", "path": str(guardian_notes)}
    assert answer(own)["data"]["status"] == "skipped"
    assert "Keep this Guardian's notes local" in answer(["mcp", "context"])["data"]
    monkeypatch.setenv(LAUNCH_ID, peer)
    assert "Keep this Guardian's notes local" not in answer(["mcp", "context"])["data"]
    monkeypatch.setenv(LAUNCH_ID, launch)
    launch_path(home, launch).unlink()
    assert "no Guardian launch" in answer(continuation(2), 1)["error"]["message"]
    assert "no Guardian launch" in answer(write, 1)["error"]["message"]
    assert not list((home / ".legion/run").glob("*.context/pack.md"))


def test_context_shows_post_refusal_for_a_removed_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: FastAPI, state: ServiceState) -> None:
    launch = caller(tmp_path, mailbox(tmp_path, "repo"))
    stores = Stores(tmp_path)
    assert launch.session_id is not None
    stores.sessions.delete(launch.session_id)
    folder = ServiceFolder(tmp_path)
    folder.publish(state)
    monkeypatch.setattr(_context_mail, "post_http", lambda _timeout: TestClient(app))

    with folder.acquire():
        context = asyncio.run(read_context(stores, launch, None, 1, None, None))

    assert "## Own mail\n\nThe Guardian session was removed." in str(context)


def test_context_reports_stopped_post_and_a_slow_reply(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    launch = caller(tmp_path, mailbox(tmp_path, "repo"))
    stores = Stores(tmp_path)

    def context() -> str:
        return str(asyncio.run(read_context(stores, launch, None, 1, None, None)))

    def slow_http(_timeout: float) -> httpx.Client:
        def slow(_request: httpx.Request) -> httpx.Response:
            Event().wait(0.75)  # wait-ok: a stalled service may cost a context call half a second
            return httpx.Response(200, json="Late mail")

        return httpx.Client(transport=httpx.MockTransport(slow))

    folder = ServiceFolder(tmp_path)
    folder.prepare()
    folder.publish(ServiceState(port=9090, health=Health(pid=42, started_at=datetime.now(UTC), version="1.2.3"), key=SecretStr("a" * 64)))
    monkeypatch.setattr(_context_mail, "post_http", slow_http)
    assert "Post service is stopped." in context()
    with folder.acquire():
        assert "Post did not answer in time. Use inbox to check letters." in context()
