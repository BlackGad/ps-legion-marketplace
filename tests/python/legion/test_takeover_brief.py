import json
import os
import shutil
import subprocess
from pathlib import Path

import anyio
import pytest
from app_fakes import make_link
from cli_runner import run
from dispatch_fakes import reserve
from lease_fakes import register_launch, write_lease
from mcp.shared.memory import create_connected_server_and_client_session
from mcp.types import TextContent

from legion.core._home import guardian_profile, settings_path
from legion.core._launch_record import launch_path
from legion.mcp.server import build
from legion.services.accounts._reading_files import reading_path
from legion.services.channels._inbox import repo_key

pytest_plugins = ["status_parity"]


@pytest.fixture
def launched(parity_home: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    repo, home = parity_home
    launch = register_launch(home, "codex", "codex-a", repo=repo, guardian="keeper")
    receipt = launch_path(home, launch)
    receipt.write_text(json.dumps({**json.loads(receipt.read_bytes()), "channel": "main"}), encoding="utf-8")
    monkeypatch.setenv("LEGION_LAUNCH_ID", launch)
    monkeypatch.setenv("CODEX_THREAD_ID", "holder-thread")
    monkeypatch.setenv("LEGION_HOME", str(home))
    return repo, home


def snapshot(root: Path) -> dict[Path, tuple[bytes, int] | None]:
    return {path: (path.read_bytes(), path.stat().st_mtime_ns) if path.is_file() else None for path in root.rglob("*")}


def git(repo: Path, *args: str) -> None:
    binary = shutil.which("git")
    assert binary is not None
    subprocess.run([binary, "-C", str(repo), *args], check=True, capture_output=True)


@pytest.mark.parametrize("mode", ["Private", "Shared"])
def test_takeover_brief_parity_and_read_only(launched: tuple[Path, Path], mode: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = launched
    if mode == "Private":
        git(repo, "rm", "--cached", "-r", ".legion")
        git(repo / ".legion", "init", "--quiet")
        git(repo / ".legion", "add", "configuration", "scripts", "state")
    assert run(["lease", "take"]) == 0
    capsys.readouterr()
    notes = settings_path(home).with_name("notes.md")
    notes.write_bytes(b"a" * (16 * 1024 - 1) + "é tail".encode())
    profile = guardian_profile(home, "keeper")
    profile.parent.mkdir(parents=True)
    profile.write_text("Guardian profile 🛡\n", encoding="utf-8", newline="\n")
    (repo / ".legion/state/handoff.md").unlink()
    assert reserve(home, "pending", repo=repo)
    reading = reading_path(home, "codex-a")
    reading.parent.mkdir(parents=True)
    reading.write_text('{"observed_at":12345,"rows":[{"window":"weekly","used":"15%"}]}', encoding="utf-8")
    reading_path(home, "claude-a").write_text('{"observed_at":67890,"rows":[]}', encoding="utf-8")
    assert run(["--home", str(home), "limits", "--id", "codex-a", "--json"]) == 0
    (saved_limits,) = json.loads(capsys.readouterr().out)
    monkeypatch.chdir(repo / ".legion/configuration")
    before = snapshot(repo.parent)

    assert run(["takeover-brief", "--json"]) == 0
    brief = json.loads(capsys.readouterr().out)
    assert brief["repository"] == {"root": str(repo.resolve()), "mode": mode}
    assert brief["launch"] == {"guardian": "keeper", "account": "codex-a", "tool": "codex", "channel": "main"}
    assert brief["settings"] == {"state": "ok", "path": str(settings_path(home).resolve())}
    assert brief["accounts"]["items"] == [{"id": "claude-a", "tool": "claude"}, {"id": "codex-a", "tool": "codex"}]
    assert brief["files"]["notes"] == {"path": str(notes.resolve()), "state": "ok", "text": "a" * (16 * 1024 - 1), "truncated": True}
    assert brief["files"]["profile"]["text"] == "Guardian profile 🛡\n"
    assert brief["files"]["handoff"]["state"] == "missing"
    for name in ("project", "workflow", "scripts"):
        assert brief["files"][name]["text"] == "fixture"
    assert brief["strategy"]["backlog"] == 0
    assert [row["id"] for row in brief["dispatches"]["items"]] == ["pending"]
    assert brief["limits"] == saved_limits
    assert brief["limits"]["observed_at"] == 12345
    assert brief["knowledge"] is None
    assert brief["inbox_pending"] is False

    async def check() -> None:
        async with create_connected_server_and_client_session(build(home)) as session:
            for arguments in ({}, {"repo": str(repo)}):
                result = await session.call_tool("takeover_brief", arguments, meta={"threadId": "holder-thread"})
                assert not result.isError
                assert result.structuredContent == brief

    anyio.run(check)
    assert run(["takeover-brief", "--json", "--repo", str(repo)]) == 0
    assert json.loads(capsys.readouterr().out) == brief
    assert snapshot(repo.parent) == before


def test_takeover_brief_uses_shared_readers_for_linked_paths(launched: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    _, home = launched
    assert run(["lease", "take"]) == 0
    capsys.readouterr()
    config = settings_path(home).parent
    settings_target = config.rename(home / "settings")
    make_link(config, settings_target)
    profile = guardian_profile(home, "keeper")
    profile_target = home / "profile"
    profile_target.mkdir()
    (profile_target / "profile.md").write_text("linked profile", encoding="utf-8")
    make_link(profile.parent, profile_target)

    assert run(["--home", str(home), "status", "--json"]) == 0
    settings = json.loads(capsys.readouterr().out)["settings"]
    assert settings["state"] == "ok"
    assert run(["takeover-brief", "--json"]) == 0
    brief = json.loads(capsys.readouterr().out)
    assert brief["settings"] == settings
    assert brief["files"]["profile"] == {"path": None, "state": "unreadable", "text": None, "truncated": False}


@pytest.mark.parametrize("case", ["free", "unreadable", "other-launch", "other-thread", "no-thread", "role", "task", "no-receipt", "wrong-repo"])
def test_takeover_brief_refuses_private_context(launched: tuple[Path, Path], case: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = launched
    if case != "free":
        assert run(["lease", "take"]) == 0
        capsys.readouterr()
    if case == "unreadable":
        write_lease(repo).write_text("broken lease", encoding="utf-8")
    if case == "other-launch":
        monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(home, "codex", "codex-a", repo=repo))
    if case == "role":
        monkeypatch.setenv("LEGION_ROLE", "member")
    if case == "task":
        monkeypatch.setenv("LEGION_TASK", "fixture.md")
    if case == "no-receipt":
        launch_path(home, os.environ["LEGION_LAUNCH_ID"]).unlink()
    if case == "wrong-repo":
        receipt = launch_path(home, os.environ["LEGION_LAUNCH_ID"])
        receipt.write_text(json.dumps({**json.loads(receipt.read_bytes()), "repo": str(repo.parent)}), encoding="utf-8")
    refusal = {"free": "(free)", "unreadable": "(unreadable)", "role": "members", "task": "members", "no-receipt": "launch receipt", "wrong-repo": "launch receipt"}.get(case, "(other)")

    async def check() -> None:
        meta = None if case == "no-thread" else {"threadId": "other-thread" if case == "other-thread" else "holder-thread"}
        async with create_connected_server_and_client_session(build(home)) as session:
            result = await session.call_tool("takeover_brief", {"repo": str(repo)}, meta=meta)
            assert result.isError
            assert result.structuredContent is None
            assert any(isinstance(item, TextContent) and refusal in item.text for item in result.content)

    # The MCP server inherits the holder thread even in the missing-metadata case.
    anyio.run(check)
    if case == "other-thread":
        monkeypatch.setenv("CODEX_THREAD_ID", "other-thread")
    if case == "no-thread":
        monkeypatch.delenv("CODEX_THREAD_ID")
    assert run(["takeover-brief", "--json"]) == 1
    result = capsys.readouterr()
    assert result.out == ""
    assert refusal in result.err


def test_takeover_brief_continuations_and_pending_inbox(launched: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = launched
    root = str(repo.resolve())
    assert run(["lease", "take"]) == 0
    capsys.readouterr()
    for row in range(60):
        assert reserve(home, f"dispatch-{row:02}", repo=repo)
    new = home / ".legion/inbox" / repo_key(root, str(repo), windows=os.name == "nt") / "new"
    new.mkdir(parents=True)
    (new / "001.json").write_text('{"from":"another","text":"hello","at":"now"}', encoding="utf-8")
    (new / "002.json").write_text("malformed", encoding="utf-8")
    (new / ".ignored.json").touch()
    (new / "folder.json").mkdir()
    (new / "writing.tmp").touch()
    monkeypatch.chdir(repo / ".legion/configuration")
    before = snapshot(new.parent)
    for _ in range(2):
        assert run(["takeover-brief", "--json"]) == 0
        brief = json.loads(capsys.readouterr().out)
        assert brief["repository"]["root"] == root
        assert brief["inbox_pending"] is True
        assert brief["dispatches"]["partial"] is True
        assert brief["dispatches"]["full_read"] == "legion status --json"
        assert len(brief["dispatches"]["items"]) < 60
    assert snapshot(new.parent) == before
    assert run(["--home", str(home), "status", "--json"]) == 0
    assert len(json.loads(capsys.readouterr().out)["dispatches"]) == 60
    assert run(["--home", str(home), "inbox", "read", "--repo", root]) == 0
    inbox = capsys.readouterr()
    assert "hello" in inbox.out
    assert "skipped unreadable inbox file 002.json" in inbox.err
    assert run(["takeover-brief", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["inbox_pending"] is False


def test_takeover_brief_uses_bounded_hub_and_handles_invalid_settings(launched: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    _, home = launched
    assert run(["lease", "take"]) == 0
    capsys.readouterr()
    hub = home / ".legion/knowledge"
    pointer = home / ".config/llm-wiki/config.json"
    pointer.parent.mkdir(parents=True)
    pointer.write_text('{"hub_path":"~/.legion/knowledge"}', encoding="utf-8")
    for row in range(41):
        topic = hub / "topics" / f"topic-{row:02}"
        topic.mkdir(parents=True)
        (topic / "_index.md").write_text(f"# Topic {row:02}", encoding="utf-8")
    file = settings_path(home)
    settings = json.loads(file.read_bytes())
    for enabled in (False, True):
        file.write_text(json.dumps({**settings, "knowledgeEnabled": enabled}), encoding="utf-8")
        assert run(["takeover-brief", "--json"]) == 0
        knowledge = json.loads(capsys.readouterr().out)["knowledge"]
        if enabled:
            assert knowledge["partial"] is True
            assert knowledge["index"] == str(hub.resolve() / "_index.md")
            assert "- Topic 00" in knowledge["text"]
            assert "- Topic 40" not in knowledge["text"]
        else:
            assert knowledge is None
    file.write_text('{"invalid":"private setting value"}', encoding="utf-8")
    assert run(["takeover-brief", "--json"]) == 0
    output = capsys.readouterr().out
    brief = json.loads(output)
    assert "private setting value" not in output
    assert brief["settings"]["state"] == "invalid"
    assert brief["accounts"]["items"] == []
    assert brief["limits"] is None
