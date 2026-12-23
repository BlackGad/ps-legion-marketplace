import json
import shutil
import subprocess
from pathlib import Path

import pytest
from cli_runner import run
from launch_fakes import read_contexts, register_launch
from legion.core._context import context_call, required_reads
from legion.core._guardian import Guardian
from legion.core._guardian_store import create_guardian
from legion.core._home import settings_path
from legion.core._launch_record import LAUNCH_ID, launch_path, read_guardian_launch
from legion.core._pack import build_place_pack
from legion.core._place import Place, find_place

pytest_plugins = ["status_parity"]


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
    assert required_reads(home, launch, [first_place, second_place]) == [context_call(second)]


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
    assert "legion mcp context" not in message
    assert run(["mcp", "context", "-p", "path", str(repo)]) == 0
    capsys.readouterr()
    assert run(write) == 0
    capsys.readouterr()
    assert run(write) == 1
    assert "legion mcp context" not in json.loads(capsys.readouterr().out)["error"]["message"]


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
    profile = create_guardian(home, Guardian("fixture-guardian", "River", ["developer"]), "My profile")
    create_guardian(home, Guardian("peer-guardian", "Stone", ["reviewer"]), "Peer profile")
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
    answer(["mcp", "context"])
    assert answer(["--home", str(home), *write, "-p", "repo", str(repo)])["data"]["status"] == "skipped"
    assert notes.read_text(encoding="utf-8").count("Use short replies") == 1
    assert "Use short replies" in answer(["mcp", "context"])["data"]
    with monkeypatch.context() as outside:
        outside.chdir(home)
        assert "Use short replies" in answer(["mcp", "context"])["data"]
    own = ["mcp", "context_write", "-p", "action", "add", "-p", "text", "Keep this Guardian's notes local", "-p", "scope", "guardian"]
    guardian_notes = profile.with_name("notes.md")
    assert answer(own)["data"] == {"status": "saved", "scope": "guardian", "path": str(guardian_notes)}
    answer(["mcp", "context"])
    assert answer(own)["data"]["status"] == "skipped"
    assert "Keep this Guardian's notes local" in answer(["mcp", "context"])["data"]
    monkeypatch.setenv(LAUNCH_ID, peer)
    assert "Keep this Guardian's notes local" not in answer(["mcp", "context"])["data"]
    monkeypatch.setenv(LAUNCH_ID, launch)
    launch_path(home, launch).unlink()
    assert "no Guardian launch" in answer(continuation(2), 1)["error"]["message"]
    assert "no Guardian launch" in answer(write, 1)["error"]["message"]
    assert not list((home / ".legion/run").glob("*.context/pack.md"))
