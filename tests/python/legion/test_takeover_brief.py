import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import anyio
import pytest
from app_fakes import make_link
from cli_runner import run
from dispatch_fakes import reserve
from launch_fakes import fixture_caller, read_contexts, register_launch
from legion.core._home import repo_key, settings_path
from legion.core._launch_record import (
    GuardianLaunch,
    launch_path,
    read_guardian_launch,
)
from legion.core._launch_writer import publish_launch
from legion.core._place import find_place
from legion.mcp.server import build
from legion.services.channels import _channel
from legion.services.context._pack import build_place_pack
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.repository import _guard
from legion.services.repository._repository import RepositoryError
from legion.services.sessions._session_store import SessionStore
from legion.services.status._remember import remember
from legion.services.stores import Stores
from legion.services.strategy import backlog_list, goals_list
from legion.services.takeover.brief import takeover_brief
from legion.services.takeover.repository import project_file_problems, repository_tag
from mcp.shared.memory import create_connected_server_and_client_session
from mcp.types import TextContent
from strategy_fixtures import seed

pytest_plugins = ["status_parity"]


@pytest.fixture
def launched(parity_home: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    repo, home = parity_home
    config = settings_path(home)
    settings = json.loads(config.read_bytes())
    # These tests use local accounts, which can override the agent command.
    settings["agents"] = [agent for agent in settings["agents"] if agent.get("worker", "local") == "local"]
    for agent in settings["agents"]:
        agent["command"] = str(home / "missing-fixture-agent")
    config.write_text(json.dumps(settings), encoding="utf-8")
    launch = register_launch(home, "codex", "codex-a", repo=repo, guardian="keeper", session=True)
    receipt = launch_path(home, launch)
    receipt.write_text(json.dumps({**json.loads(receipt.read_bytes()), "channel": "main", "channelKind": "telegram"}), encoding="utf-8")
    monkeypatch.setenv("LEGION_LAUNCH_ID", launch)
    monkeypatch.setenv("LEGION_HOME", str(home))
    read_active(home)
    return repo, home


def snapshot(root: Path) -> dict[Path, tuple[bytes, int] | None]:
    # Git refreshes its own index cache when it reports status; that is not a Legion change.
    return {path: (path.read_bytes(), path.stat().st_mtime_ns) if path.is_file() else None for path in root.rglob("*") if path.parent.name != ".git" or path.name != "index"}


def assert_failed_answer(capsys: pytest.CaptureFixture[str], message: str, *, code: str = "failed") -> None:
    result = capsys.readouterr()
    assert result.err == ""
    answer = json.loads(result.out)
    error = answer.pop("error")
    assert answer == {"ok": False, "data": None, "warnings": []}
    assert error["code"] == code
    assert message in error["message"]


def git(repo: Path, *args: str) -> None:
    binary = shutil.which("git")
    assert binary is not None
    subprocess.run([binary, "-C", str(repo), *args], check=True, capture_output=True)


def commit(repo: Path) -> None:
    git(repo, "-c", "user.name=Fixture Owner", "-c", "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "Fixture")


@pytest.fixture
def private_repo(launched: tuple[Path, Path]) -> Path:
    repo, home = launched
    git(repo, "rm", "--cached", "-r", ".legion")
    git(repo / ".legion", "init", "--quiet")
    git(repo / ".legion", "add", "configuration", "scripts", "state")
    read_active(home)
    return repo


def read_active(home: Path) -> None:
    read_contexts(home, os.environ["LEGION_LAUNCH_ID"])


def context_add(text: str, *args: str) -> list[str]:
    return ["mcp", "context_write", "-p", "action", "add", "-p", "text", text, *args]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("scope", "relative_path", "heading"),
    [
        ("team", ".legion/configuration/workflow.md", "Repository choices"),
        ("global", ".legion/configuration/notes.md", "Working preferences and lessons"),
        ("knowledge", ".legion/knowledge-candidates.md", None),
    ],
)
def test_context_write_routes_and_reuses_first_capture(
    launched: tuple[Path, Path], scope: str, relative_path: str, heading: str | None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, home = launched
    path = (repo if scope == "team" else home) / relative_path
    if heading:
        path.write_bytes(b"# Fixture\r\n")
    read_active(home)
    remembered = "Use українська in reports 📝"
    command = context_add("  " + remembered + "  ", "-p", "scope", scope, "-p", "repo", str(repo))
    assert run(command) == 0
    assert json.loads(capsys.readouterr().out)["data"] == {"status": "saved", "scope": scope, "path": str(path.resolve())}
    saved = path.read_bytes()
    assert re.search(rb"(?m)^- \d{4}-\d{2}-\d{2} " + re.escape(f"— {remembered}".encode()) + rb"\r?$", saved)
    assert saved.count(remembered.encode()) == 1
    if heading:
        assert saved.startswith(f"# Fixture\r\n\r\n## {heading}\r\n".encode())
        assert saved.endswith(b"\r\n")
    read_active(home)
    assert run(command) == 0
    assert json.loads(capsys.readouterr().out)["data"]["status"] == "skipped"
    assert path.read_bytes() == saved

    successor = register_launch(home, "claude", "claude-a", repo=repo, session=True)
    monkeypatch.setenv("LEGION_LAUNCH_ID", successor)
    assert run(["mcp", "context"]) == 0
    capsys.readouterr()
    assert path.read_bytes() == saved


@pytest.mark.integration
def test_context_write_repo_is_personal_and_reuses_resolved_repository_key(launched: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = launched
    command = context_add("Personal repository choice")
    assert run(command) == 0
    receipt = json.loads(capsys.readouterr().out)["data"]
    assert (receipt["scope"], receipt["status"]) == ("repo", "saved")
    path = Path(receipt["path"])
    assert path.parent.parent == home / ".legion/repos"
    assert path.name == "notes.md"
    saved = path.read_bytes()
    assert saved.startswith(b"## Repository choices\n")
    assert b"Personal repository choice" in saved
    assert (repo / ".legion/configuration/workflow.md").read_text(encoding="utf-8") == "fixture"

    read_active(home)
    alias = repo.parent / "alias"
    make_link(alias, repo)
    for location in (Path(), alias, repo / ".legion/configuration"):
        assert run([*command, "-p", "repo", str(location)]) == 0
        assert json.loads(capsys.readouterr().out)["data"] == {**receipt, "status": "skipped"}
        assert path.read_bytes() == saved

    successor = register_launch(home, "claude", "claude-a", repo=repo, session=True)
    monkeypatch.setenv("LEGION_LAUNCH_ID", successor)
    assert run(["mcp", "context"]) == 0
    capsys.readouterr()
    assert re.fullmatch(r"repo-[a-f0-9]{12}", path.parent.name)
    assert path.parent.name == repo_key(repo)


@pytest.mark.integration
@pytest.mark.parametrize("scope", ["global", "repo"])
def test_context_write_files_personal_overrides(launched: tuple[Path, Path], scope: str, capsys: pytest.CaptureFixture[str]) -> None:
    _, home = launched
    settings_path(home).with_name("notes.md").write_text("## Working preferences and lessons\n", encoding="utf-8")
    read_active(home)
    command = context_add("Use the agreed rule", "-p", "scope", scope)
    assert run([*command, "-p", "override", "true"]) == 0
    receipt = json.loads(capsys.readouterr().out)["data"]
    path = Path(receipt["path"])
    saved = path.read_bytes()
    assert re.search(r"(?m)^## Overrides\n\n- \d{4}-\d{2}-\d{2} — Use the agreed rule$", path.read_text(encoding="utf-8"))
    read_active(home)
    assert run([*command, "-p", "override", "true"]) == 0
    assert json.loads(capsys.readouterr().out)["data"] == {**receipt, "status": "skipped"}
    assert path.read_bytes() == saved
    assert run(command) == 0
    assert json.loads(capsys.readouterr().out)["data"]["status"] == "saved"
    assert path.read_bytes().count(b"Use the agreed rule") == 2


@pytest.mark.integration
@pytest.mark.parametrize("scope", ["team", "knowledge"])
def test_context_write_refuses_override_for_nonpersonal_scopes(launched: tuple[Path, Path], scope: str, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = launched
    assert run(context_add("Owner choice", "-p", "scope", scope, "-p", "override", "true")) == 1
    assert_failed_answer(capsys, "personal")
    assert (repo / ".legion/configuration/workflow.md").read_text(encoding="utf-8") == "fixture"
    assert not (home / ".legion/knowledge-candidates.md").exists()


@pytest.mark.integration
@pytest.mark.parametrize(
    ("scope", "mode", "refusal"),
    [
        ("team", "Private", "Shared mode"),
        ("team", "none", "Shared mode"),
        ("repo", "none", "This folder has no usable .legion setup. In a Git repository, legion repository setup creates it."),
    ],
)
def test_context_write_refuses_scope_for_repository_mode(launched: tuple[Path, Path], scope: str, mode: str, refusal: str, request: pytest.FixtureRequest, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = launched
    if mode == "Private":
        request.getfixturevalue("private_repo")
    else:
        git(repo, "rm", "--cached", ".legion/configuration/workflow.md")
    assert run(context_add("Repository choice", "-p", "scope", scope)) == 1
    assert_failed_answer(capsys, refusal)
    assert (repo / ".legion/configuration/workflow.md").read_text(encoding="utf-8") == "fixture"
    assert not (home / ".legion/repos").exists()


@pytest.mark.integration
@pytest.mark.parametrize(
    ("case", "refusal"), [("role", "member sessions"), ("task", "member sessions"), ("no-launch", "no Guardian"), ("no-receipt", "no Guardian"), ("unread-session", "Read current context")]
)
def test_context_write_refuses_without_a_guardian_launch(launched: tuple[Path, Path], case: str, refusal: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = launched
    if case == "role":
        monkeypatch.setenv("LEGION_ROLE", "member")
    elif case == "task":
        monkeypatch.setenv("LEGION_TASK", "fixture.md")
    elif case == "no-launch":
        monkeypatch.delenv("LEGION_LAUNCH_ID")
    elif case == "unread-session":
        monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(home, repo=repo, session=True))
    else:
        launch_path(home, os.environ["LEGION_LAUNCH_ID"]).unlink()
    assert run(context_add("Owner choice")) == 1
    assert_failed_answer(capsys, refusal, code="refused" if case in {"role", "task"} else "failed")
    assert (repo / ".legion/configuration/workflow.md").read_text(encoding="utf-8") == "fixture"


@pytest.mark.integration
@pytest.mark.usefixtures("private_repo")
def test_context_write_revalidates_the_receipt_after_waiting(launched: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    repo, home = launched
    workflow = repo / ".legion/configuration/workflow.md"
    real_guard = _guard.guard

    def guard_then_lose_the_receipt(*args: Any, **kwargs: Any) -> Any:
        # The receipt disappears while this save waits for the repository guard.
        launch_path(home, os.environ["LEGION_LAUNCH_ID"]).unlink()
        return real_guard(*args, **kwargs)

    monkeypatch.setattr(_guard, "guard", guard_then_lose_the_receipt)
    with pytest.raises(RepositoryError, match="Guardian launch receipt changed"):
        remember(repo, Stores(home), "Owner choice", "repo", fixture_caller(home))
    assert workflow.read_text(encoding="utf-8") == "fixture"


@pytest.mark.integration
def test_context_write_refuses_linked_destination(launched: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    repo, _ = launched
    directory = repo / ".legion/configuration"
    outside = repo.parent / "outside"
    directory.rename(outside)
    make_link(directory, outside)
    before = snapshot(outside)
    assert run(context_add("Owner choice", "-p", "scope", "team", "-p", "repo", str(repo))) == 1
    assert_failed_answer(capsys, "link")
    assert snapshot(outside) == before


@pytest.mark.integration
def test_context_write_repo_saves_with_linked_scratch(private_repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = private_repo
    outside = repo.parent / "outside"
    scratch = repo / ".legion/temp"
    scratch.mkdir(parents=True, exist_ok=True)
    scratch.rename(outside)
    make_link(scratch, outside)
    before = snapshot(outside)

    assert run(context_add("Owner choice", "-p", "repo", str(repo))) == 0
    assert json.loads(capsys.readouterr().out)["data"]["status"] == "saved"
    assert " — Owner choice" in (repo / ".legion/configuration/workflow.md").read_text(encoding="utf-8")
    assert snapshot(outside) == before


@pytest.mark.integration
@pytest.mark.parametrize("text", ["  ", "two\nlines", "two\r\nlines", "two\u2028lines"])
@pytest.mark.usefixtures("launched")
def test_context_write_requires_one_nonempty_line(text: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(context_add(text)) == 1
    assert_failed_answer(capsys, "one non-empty line")


@pytest.mark.integration
@pytest.mark.usefixtures("private_repo")
def test_context_write_mcp_saves_for_the_callers_launch(launched: tuple[Path, Path]) -> None:
    repo, home = launched
    workflow = repo / ".legion/configuration/workflow.md"

    async def check() -> None:
        async with create_connected_server_and_client_session(build(home)) as session:
            result = await session.call_tool("context_write", {"action": "add", "text": "--flag у звіті", "repo": str(repo), "override": True})
            assert not result.isError
            assert result.structuredContent == {"status": "saved", "scope": "repo", "path": str(workflow.resolve())}
            result = await session.call_tool("context_write", {"action": "add", "text": "Global preference", "scope": "global"})
            assert not result.isError
            result = await session.call_tool("context_write", {"action": "add", "text": "Team choice", "scope": "team"})
            assert result.isError
            assert any(isinstance(item, TextContent) and "Shared mode" in item.text for item in result.content)

    notes = settings_path(home).with_name("notes.md")
    notes.write_text("", encoding="utf-8")
    read_active(home)
    anyio.run(check)
    text = workflow.read_text(encoding="utf-8")
    assert "## Overrides\n" in text
    assert text.endswith(" — --flag у звіті\n")
    assert notes.read_text(encoding="utf-8").startswith("## Working preferences and lessons\n")


@pytest.mark.integration
def test_context_write_mcp_refuses_legion_home_pointing_to_legion_folder(launched: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    repo, home = launched
    legion_folder = home / ".legion"
    monkeypatch.setenv("LEGION_HOME", str(legion_folder))

    async def check() -> None:
        async with create_connected_server_and_client_session(build()) as session:
            result = await session.call_tool("context_write", {"action": "add", "text": "Lesson candidate", "scope": "knowledge", "repo": str(repo)})
            assert result.isError
            assert any(isinstance(item, TextContent) and "LEGION_HOME points to the .legion folder" in item.text for item in result.content)

    anyio.run(check)
    assert not (legion_folder / ".legion").exists()


@pytest.mark.integration
@pytest.mark.usefixtures("private_repo")
def test_context_write_keeps_existing_markdown_and_first_date(launched: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = launched
    workflow = repo / ".legion/configuration/workflow.md"
    initial = "\ufeff## Repository choices\r\n\r\n- 2001-01-01 — Old choice\r\n- Plain choice\r\n\r\n## Delivery\r\n- New choice\r\n\r\n## For every agent\r\n- Existing note\r\n"
    workflow.write_bytes(initial.encode())
    read_active(home)
    for choice in ("Old choice", "Plain choice"):
        assert run(context_add(choice)) == 0
        assert json.loads(capsys.readouterr().out)["data"]["status"] == "skipped"
        assert workflow.read_bytes() == initial.encode()
    assert run(context_add("New choice")) == 0
    assert json.loads(capsys.readouterr().out)["data"]["status"] == "saved"
    before, after = initial.split("\r\n\r\n## Delivery")
    updated = workflow.read_bytes().decode()
    assert updated.startswith(before + "\r\n- ")
    assert updated.endswith(" — New choice\r\n\r\n## Delivery" + after)


@pytest.mark.integration
@pytest.mark.usefixtures("private_repo")
def test_context_write_and_pack_recognize_real_headings_outside_code_blocks(launched: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = launched
    workflow = repo / ".legion/configuration/workflow.md"
    example = "## Task\n\n```md\n## Overrides ###\n- Owner choice\n- Example choice\n```\n"
    heading = "## Overrides ###\n\n"
    nested = "### Detail\n- Nested choice\n"
    workflow.write_bytes((example + heading + nested).encode())
    read_active(home)
    assert run(context_add("Owner choice", "-p", "override", "true")) == 0
    assert json.loads(capsys.readouterr().out)["data"]["status"] == "saved"
    assert re.fullmatch(re.escape(example + heading) + r"- \d{4}-\d{2}-\d{2} — Owner choice\n\n" + re.escape(nested), workflow.read_text(encoding="utf-8"))

    place = find_place(repo, home)
    pack = build_place_pack(home, place, launch_place=place)
    assert "Owner choice" in pack.text
    assert "Nested choice" in pack.text


@pytest.mark.integration
def test_context_write_refuses_to_create_candidates_inside_the_hub(launched: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    _, home = launched
    settings = settings_path(home)
    settings.write_text(json.dumps({**json.loads(settings.read_bytes()), "knowledgeEnabled": True}), encoding="utf-8")
    pointer = home / ".config/llm-wiki/config.json"
    pointer.parent.mkdir(parents=True)
    pointer.write_text('{"hub_path":"~/.legion"}', encoding="utf-8")
    assert run(context_add("Lesson candidate", "-p", "scope", "knowledge")) == 1
    assert_failed_answer(capsys, "outside the knowledge hub")
    assert not (home / ".legion/knowledge-candidates.md").exists()


@pytest.mark.integration
def test_global_notes_saved_from_two_repositories_at_once_both_stay(launched: tuple[Path, Path]) -> None:
    repo, home = launched
    other_repo = repo.parent / "other"
    other_repo.mkdir()
    git(other_repo, "init", "--quiet")
    first_launch = os.environ["LEGION_LAUNCH_ID"]
    other_launch = register_launch(home, "claude", "claude-a", repo=other_repo, session=True)
    notes = settings_path(home).with_name("notes.md")
    notes.write_text("## Working preferences and lessons\n", encoding="utf-8")

    read_active(home)
    read_contexts(home, other_launch)

    def save(folder: Path, launch: str, choice: str) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            [sys.executable, "-I", "-m", "legion.cli", *context_add(choice, "-p", "scope", "global", "-p", "repo", str(folder))],
            env={**os.environ, "LEGION_LAUNCH_ID": launch},
            capture_output=True,
            check=False,
        )

    with ThreadPoolExecutor(2) as writers:
        inputs = [(repo, first_launch, "First choice"), (other_repo, other_launch, "Second choice")]
        results = [writers.submit(save, *values) for values in inputs]
        completed = [result.result() for result in results]
    # The later save can find newer notes than its Guardian has read. It then reads and saves again.
    assert 0 in [result.returncode for result in completed]
    for (folder, launch, choice), initial in zip(inputs, completed, strict=True):
        result = initial
        if initial.returncode:
            assert "Read current context" in json.loads(result.stdout)["error"]["message"]
            read_contexts(home, launch)
            result = save(folder, launch, choice)
        assert result.returncode == 0
        assert json.loads(result.stdout)["data"]["status"] == "saved"
    lines = notes.read_text(encoding="utf-8").splitlines()
    assert {line.split(" — ")[1] for line in lines if line.startswith("- ")} == {"First choice", "Second choice"}


TAKEOVER = ["mcp", "status", "-p", "view", "takeover"]


def read_brief(capsys: pytest.CaptureFixture[str], *args: str, home: Path | None = None) -> dict:
    assert run([*(["--home", str(home)] if home is not None else []), *TAKEOVER, *args]) == 0
    answer = json.loads(capsys.readouterr().out)
    assert answer["ok"] is True
    assert answer["warnings"] == []
    return answer["data"]


def take_brief(capsys: pytest.CaptureFixture[str]) -> dict:
    return read_brief(capsys)


def handoff_path(home: Path) -> Path:
    launch = read_guardian_launch(home, os.environ["LEGION_LAUNCH_ID"])
    assert launch is not None
    assert launch.session_id
    return SessionStore(home).sessions_folder() / launch.session_id / "handoff.md"


def test_brief_reads_callers_session_handoff(launched: tuple[Path, Path]) -> None:
    repo, home = launched
    path = handoff_path(home)
    legacy = repo / ".legion/state/handoff/keeper.md"
    legacy.parent.mkdir(parents=True)
    legacy.write_text("Keep old files untouched.", encoding="utf-8")
    for data, state, text in (
        (None, "missing", None),
        (b"", "empty", ""),
        (b"## Now\nReview changes.\n", "ok", "## Now\nReview changes.\n"),
        (b"\xff", "damaged", None),
    ):
        if data is not None:
            path.write_bytes(data)
        brief = takeover_brief(repo, SessionStore(home), fixture_caller(home))
        assert brief.files["handoff"].model_dump() == {"path": str(path), "state": state, "text": text, "truncated": False}
        assert ("handoff.md" in brief.tags) == (state != "damaged")
        if state == "missing":
            assert brief.tags == {"handoff.md": "none"}
        if state == "damaged":
            assert any(f"damaged handoff at {path}" in warning and "Restore a regular UTF-8 file" in warning for warning in brief.warnings)


def test_brief_marks_linked_scripts_unreadable(launched: tuple[Path, Path]) -> None:
    repo, home = launched
    scripts = repo / ".legion/scripts"
    outside = scripts.rename(repo.parent / "outside-scripts")
    make_link(scripts, outside)

    entry = takeover_brief(repo, SessionStore(home), fixture_caller(home)).files["scripts"]
    assert entry.state == "unreadable"
    assert entry.text is None


@pytest.mark.parametrize("case", ["valid", "empty", "interrupted", "linked", "unreadable-git"])
def test_repository_tag_reads_the_head_without_writing(tmp_path: Path, case: str) -> None:
    git_dir = tmp_path / ".git"
    warnings: list[str] = []
    if case == "unreadable-git":
        git_dir.write_bytes(b"\xff")
    else:
        head = git_dir / "legion"
        if case == "linked":
            head = tmp_path / "other"
            head.mkdir()
            make_link(git_dir / "legion", head)
        else:
            head.mkdir(parents=True)
        pending = {"tag": "0000000002", "by": "keeper", "what": "write", "files": []} if case == "interrupted" else None
        (head / "head.json").write_text(json.dumps({"last": "" if case == "empty" else "0000000001", "pending": pending}), encoding="utf-8")
    before = snapshot(tmp_path)
    assert repository_tag(tmp_path, warnings) == ("0000000001" if case == "valid" else None)
    assert warnings == {
        "linked": ["links are not followed"],
        "unreadable-git": ["The newest tag is unavailable: the .git marker file is not readable text."],
    }.get(case, [])
    assert snapshot(tmp_path) == before


def test_linked_project_file_is_reported(tmp_path: Path) -> None:
    configuration = tmp_path / "configuration"
    configuration.mkdir()
    (configuration / "project.json").write_text('{"schemaVersion":1}', encoding="utf-8")
    make_link(tmp_path / ".legion/configuration", configuration)
    [problem] = project_file_problems(tmp_path)
    assert problem["problem"] == "project.json is reached through a link"
    assert "real copy" in problem["fix"]


@pytest.mark.integration
def test_context_holds_owner_text_hub_index_and_candidates_path(launched: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = launched
    settings = settings_path(home)
    settings.write_text(json.dumps({**json.loads(settings.read_bytes()), "knowledgeEnabled": True}), encoding="utf-8")
    settings.with_name("notes.md").write_text("## Working preferences and lessons\n- Owner note: answer in short lines\n", encoding="utf-8")
    candidates = "- Candidate lesson: retry the flaky fixture once\n"
    (home / ".legion/knowledge-candidates.md").write_bytes(candidates.encode())
    handoff = handoff_path(home)
    prefix = "## Now\nCheck logs.\n## Evidence\n"
    preview = prefix + "é" * ((16384 - len(prefix.encode())) // 2)
    pending = "é\n- Unreconciled launch: dispatch-example\n"
    handoff.write_bytes((preview + pending).encode("utf-8"))
    hub = home / ".legion/knowledge"
    hub.mkdir()

    assert run(["mcp", "context"]) == 0
    pack = json.loads(capsys.readouterr().out)["data"]
    assert "Owner note: answer in short lines" in pack
    assert f"Knowledge hub index: {hub / '_index.md'}" in pack
    assert f"Lesson candidates: {home / '.legion/knowledge-candidates.md'}" in pack
    assert candidates not in pack
    assert "Unreconciled launch" not in pack

    monkeypatch.chdir(repo)
    brief = read_brief(capsys)
    assert "knowledge_candidates" not in brief["files"]
    assert brief["files"]["handoff"] == {"path": str(handoff), "state": "ok", "text": preview, "truncated": True}
    assert brief["tags"] == {}
    assert Path(brief["files"]["handoff"]["path"]).read_text(encoding="utf-8") == preview + pending

    assert read_brief(capsys, home=home) == brief


@pytest.mark.integration
@pytest.mark.parametrize("mode", ["Private", "Shared"])
def test_takeover_brief_matches_with_explicit_repo_and_only_touches_activity(launched: tuple[Path, Path], mode: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = launched
    if mode == "Private":
        git(repo, "rm", "--cached", "-r", ".legion")
        git(repo / ".legion", "init", "--quiet")
        git(repo / ".legion", "add", "configuration", "scripts", "state")
    assert reserve(home, "pending", repo=repo)
    monkeypatch.chdir(repo / ".legion/configuration")
    before = snapshot(repo.parent)

    brief = read_brief(capsys)
    assert brief["strategy"]["tags"] == {}
    assert brief["strategy"]["interrupted"] == "Legion's tag record is missing or unreadable; run legion repair"
    assert brief["repository"] == {"root": str(repo.resolve()), "mode": mode, "newest_tag": None}
    assert brief["launch"] == {"guardian": "keeper", "account": "codex-a", "tool": "codex", "channel": "main", "session": handoff_path(home).parent.name}
    assert brief["settings"] == {"state": "ok", "path": str(settings_path(home).resolve())}
    assert brief["accounts"]["items"] == [{"id": "claude-a", "tool": "claude"}, {"id": "codex-a", "tool": "codex"}]
    assert set(brief["files"]) == {"project", "scripts", "handoff"}
    assert brief["files"]["handoff"]["state"] == "missing"
    assert json.loads(brief["files"]["project"]["text"]) == {"schemaVersion": 1}
    assert brief["files"]["scripts"]["text"] == "fixture"
    assert brief["strategy"]["backlog"] == 0
    assert [row["id"] for row in brief["dispatches"]["items"]] == ["pending"]
    assert brief["limits"] == ["claude-a: unknown (tool missing)", "codex-a: unknown (tool missing)"]
    assert brief["inbox_pending"] is False

    assert read_brief(capsys, "-p", "repo", str(repo), home=home) == brief
    after = snapshot(repo.parent)
    [conversation] = handoff_path(home).parent.glob("conversations/*.json")
    first, last = before.pop(conversation), after.pop(conversation)
    assert first is not None
    assert last is not None
    assert last[0] == first[0]
    assert last[1] > first[1]
    # Reading strategy takes the repository guard. On POSIX its empty lock file can remain after release.
    guard = repo / ".git/overseer.lock.takeover"
    for files in (before, after):
        if guard in files:
            entry = files.pop(guard)
            assert entry is not None
            assert entry[0] == b""
    assert after == before

    head = _guard.guard_path(repo).parent / "legion/head.json"
    head.parent.mkdir(parents=True, exist_ok=True)
    head.write_text('{"last":"0000000001","pending":null}', encoding="utf-8")
    assert read_brief(capsys)["repository"]["newest_tag"] == "0000000001"


@pytest.mark.integration
def test_takeover_brief_uses_shared_readers_for_linked_paths(launched: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    _, home = launched
    config = settings_path(home).parent
    settings_target = config.rename(home / "settings")
    make_link(config, settings_target)

    assert run(["--home", str(home), "status", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)["data"]
    assert all(issue["code"] != "settings.invalid" for issue in report["issues"])
    brief = read_brief(capsys)
    assert brief["settings"] == {"state": "ok", "path": str(settings_path(home))}
    assert brief["limits"] == ["claude-a: unknown (tool missing)", "codex-a: unknown (tool missing)"]


@pytest.mark.integration
@pytest.mark.parametrize("case", ["no-launch", "role", "task", "no-receipt"])
def test_takeover_brief_refuses_callers_without_a_guardian_launch(launched: tuple[Path, Path], case: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = launched
    if case == "no-launch":
        monkeypatch.delenv("LEGION_LAUNCH_ID")
    if case == "role":
        monkeypatch.setenv("LEGION_ROLE", "member")
    if case == "task":
        monkeypatch.setenv("LEGION_TASK", "fixture.md")
    if case == "no-receipt":
        launch_path(home, os.environ["LEGION_LAUNCH_ID"]).unlink()
    assert run(TAKEOVER) == 1
    if case in ("role", "task"):
        assert_failed_answer(capsys, "The Legion bridge refuses member sessions", code="refused")
    else:
        assert_failed_answer(capsys, f"no Guardian launch for {repo}")


@pytest.mark.integration
def test_takeover_lists_main_and_linked_worktree_runs_from_a_session_started_elsewhere(launched: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    repo, home = launched
    commit(repo)
    lane = repo.parent / "lane"
    git(repo, "worktree", "add", "--detach", str(lane))
    plain = repo.parent / "plain"
    plain.mkdir()
    assert reserve(home, "main-run", repo=repo)
    assert reserve(home, "lane-run", repo=lane)
    monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(home, "codex", "codex-a", repo=plain, guardian="keeper"))

    brief = takeover_brief(lane, SessionStore(home), fixture_caller(home))

    assert brief.repository.root == str(repo.resolve())
    assert brief.repository.mode == "Shared"
    assert {row.id for row in brief.dispatches.items} == {"main-run", "lane-run"}


@pytest.mark.integration
def test_brief_accepts_a_peer_guardian_without_a_holder(launched: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = launched
    monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(home, "claude", "claude-a", repo=repo, guardian="peer"))
    brief = read_brief(capsys)
    assert brief["launch"]["guardian"] == "peer"
    assert brief["launch"]["session"] is None
    assert "handoff" not in brief["files"]


@pytest.mark.integration
def test_takeover_brief_continuations_and_pending_inbox(launched: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = launched
    root = str(repo.resolve())
    for row in range(60):
        assert reserve(home, f"dispatch-{row:02}", repo=repo)
    new = home / ".legion/inbox/keeper/new"
    new.mkdir(parents=True)
    (new / "001.json").write_text('{"from":"another","text":"hello","at":"now"}', encoding="utf-8")
    (new / "002.json").write_text("malformed", encoding="utf-8")
    (new / ".ignored.json").touch()
    (new / "folder.json").mkdir()
    (new / "writing.tmp").touch()
    monkeypatch.chdir(repo / ".legion/configuration")
    before = snapshot(new.parent)
    for _ in range(2):
        brief = read_brief(capsys)
        assert brief["repository"]["root"] == root
        assert brief["inbox_pending"] is True
        assert brief["dispatches"]["partial"] is True
        assert brief["dispatches"]["full_read"] == "legion mcp status -p view takeover -p full true"
        assert len(brief["dispatches"]["items"]) < 60
    assert snapshot(new.parent) == before
    assert run(["--home", str(home), "mcp", "status", "-p", "view", "takeover", "-p", "full", "true"]) == 0
    assert len(json.loads(capsys.readouterr().out)["data"]["dispatches"]["items"]) == 60
    assert run(["mcp", "inbox"]) == 0
    inbox = json.loads(capsys.readouterr().out)
    assert [message["text"] for message in inbox["data"]["messages"]] == ["hello"]
    assert inbox["warnings"] == ["skipped unreadable message file 002.json"]
    assert read_brief(capsys)["inbox_pending"] is False


@pytest.mark.integration
def test_brief_inbox_pending_is_per_guardian(launched: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = launched
    inbox = home / ".legion/inbox"
    for guardian, pending in (("peer", False), ("keeper", True)):
        new = inbox / guardian / "new"
        new.mkdir(parents=True)
        (new / "001.json").write_text('{"from":"another","text":"hello","at":"now"}', encoding="utf-8")
        assert read_brief(capsys, "-p", "repo", str(repo))["inbox_pending"] is pending


@pytest.mark.integration
def test_takeover_reports_channel_pending(launched: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = launched
    for channel in ("other", "main"):
        new = home / ".legion/messages/keeper" / channel / "new"
        new.mkdir(parents=True)
        (new / "001.json").write_text('{"id":"17","from":"owner","text":"hello","at":"now","reply_to":null,"files":[]}', encoding="utf-8")
        assert read_brief(capsys, "-p", "repo", str(repo))["channel_pending"] is (channel == "main")
    for guardian, expected in (("peer", []), ("keeper", ["17"])):
        profile = home / ".legion/guardians" / guardian / "profile.md"
        profile.parent.mkdir(parents=True)
        profile.write_text(f"# {guardian}\n", encoding="utf-8")
        removed = "removed: channel main"
        if guardian == "peer":
            removed += f" from session {handoff_path(home).parent.name} (active just now). Unread messages stay saved; add the channel again for keeper to read them."
        assert _channel.remove(SessionStore(home), "main") == removed
        brief = read_brief(capsys, "-p", "repo", str(repo))
        assert brief["launch"]["channel"] == ""
        assert brief["channel_pending"] is False
        assert _channel.add(GuardianStore(home), "main", "telegram", "123", guardian) == "added: channel main"
        launch_id = register_launch(home, "claude", "claude-a", repo=repo, guardian=guardian)
        publish_launch(home, GuardianLaunch("claude", "claude-a", launch_id, guardian=guardian, repo=repo, channel="main", channel_kind="telegram"))
        monkeypatch.setenv("LEGION_LAUNCH_ID", launch_id)
        assert read_brief(capsys, "-p", "repo", str(repo))["channel_pending"] is bool(expected)
        assert run(["mcp", "channel"]) == 0
        assert [message["id"] for message in json.loads(capsys.readouterr().out)["data"]["messages"]] == expected
        assert read_brief(capsys, "-p", "repo", str(repo))["channel_pending"] is False
    monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(home, "codex", "codex-a", repo=repo, guardian="keeper"))
    assert read_brief(capsys, "-p", "repo", str(repo))["channel_pending"] is False


@pytest.mark.integration
def test_takeover_brief_handles_invalid_settings(launched: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    _, home = launched
    file = settings_path(home)
    file.write_text('{"invalid":"private setting value"}', encoding="utf-8")
    assert run(TAKEOVER) == 0
    output = capsys.readouterr().out
    brief = json.loads(output)["data"]
    assert "private setting value" not in output
    assert brief["settings"]["state"] == "invalid"
    assert brief["accounts"]["items"] == []
    assert brief["limits"] == []


@pytest.mark.integration
def test_brief_strategy_tags_are_union_of_lists(launched: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    repo, _ = launched
    seed(repo)
    git(repo, "add", "--", ".legion/state")
    commit(repo)
    capsys.readouterr()

    strategy = read_brief(capsys)["strategy"]
    assert strategy["goal"] == "Build docs"
    assert strategy["backlog"] == 2
    assert strategy["interrupted"] is None
    assert strategy["tags"] == {**goals_list(repo).tags, **backlog_list(repo).tags}
    assert len({tag for tag in strategy["tags"].values() if tag != "none"}) == 1


@pytest.mark.integration
def test_brief_survives_a_strategy_error_with_the_message(launched: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    repo, _ = launched
    seed(repo)
    git(repo, "add", "--", ".legion/state")
    commit(repo)
    capsys.readouterr()

    with _guard.guard(repo):
        strategy = read_brief(capsys)["strategy"]
    assert (strategy["goal"], strategy["backlog"]) == ("Build docs", 2)
    assert (strategy["tags"], strategy["interrupted"]) == ({}, "strategy is busy; try again")


@pytest.mark.integration
def test_brief_keeps_the_readable_summary_when_state_cannot_be_read(launched: tuple[Path, Path], capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    repo, _ = launched
    seed(repo)
    git(repo, "add", "--", ".legion/state")
    commit(repo)
    capsys.readouterr()
    original_bytes, original_iterdir = Path.read_bytes, Path.iterdir

    def unreadable_file(path: Path) -> bytes:
        if path.name == "order.json":
            raise PermissionError("denied")
        return original_bytes(path)

    def unreadable_folder(path: Path) -> Iterator[Path]:
        if path.name == "backlog":
            raise PermissionError("denied")
        return original_iterdir(path)

    monkeypatch.setattr(Path, "read_bytes", unreadable_file)
    monkeypatch.setattr(Path, "iterdir", unreadable_folder)
    strategy = read_brief(capsys)["strategy"]
    assert strategy["goal"] == "Build docs"
    assert strategy["backlog"] == 0
    assert strategy["tags"] == {}
    assert "could not read" in strategy["interrupted"]
