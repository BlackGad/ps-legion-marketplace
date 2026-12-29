# The member's exit code in a sealed result when its commits cannot be packaged.
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from test_dispatch import git

from legion.services.runs._named_run import MemberCommand, NamedRun, _seal

UNKNOWN_COMMIT = "1" * 40


@pytest.mark.integration
def test_supervisor_seals_the_admitted_session_instead_of_the_streams(tmp_path: Path) -> None:
    root = tmp_path / "run"
    (root / "repo").mkdir(parents=True)
    (root / "brief.md").write_text("test brief", encoding="utf-8")
    (root / "staged").write_text(UNKNOWN_COMMIT, encoding="ascii")
    admitted = "11111111-1111-4111-8111-111111111111"
    quoted = "22222222-2222-4222-8222-222222222222"
    (root / "launch.json").write_text(
        json.dumps({"args": [], "stdin": False, "mode": "review", "author": ["Fixture", "fixture@example.invalid"], "session": admitted}),
        encoding="utf-8",
    )
    command = [sys.executable, "-I", "-c", f"import sys; print('session id: {quoted}'); print('session id: {quoted}', file=sys.stderr)"]
    NamedRun(root, within=tmp_path).supervise(lambda _launch: MemberCommand("copilot", command, os.environ.copy()))
    result = root / "result"
    manifest = json.loads((result / "result.json").read_text(encoding="utf-8"))
    assert manifest["exit"] == 0
    assert manifest["session"] == admitted
    assert quoted in (result / "stdout.tail").read_text(encoding="utf-8")
    assert quoted in (result / "stderr.tail").read_text(encoding="utf-8")


@pytest.mark.integration
def test_supervisor_keeps_limited_files_when_its_bundle_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "run"
    repo = root / "repo"
    repo.mkdir(parents=True)
    git(repo, "init", "--quiet", "--template=")
    git(repo, "config", "user.name", "Fixture")
    git(repo, "config", "user.email", "fixture@example.invalid")
    git(repo, "commit", "--quiet", "--allow-empty", "-m", "Initial")
    (root / "brief.md").write_text("test brief", encoding="utf-8")
    (root / "staged").write_text(git(repo, "rev-parse", "HEAD"), encoding="ascii")
    (root / "launch.json").write_text(
        json.dumps({"args": [], "stdin": False, "mode": "build", "author": ["Fixture", "fixture@example.invalid"], "commit_title": "Fixture work"}),
        encoding="utf-8",
    )
    run = subprocess.run

    def fail_bundle(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[Any]:
        if "bundle" in command and "create" in command:
            (private,) = root.parent.glob(f"commit-{root.name}-*")
            assert command[1:3] == ["-C", str(private)]
            assert f"--git-dir={private / '.git'}" in command
            raise subprocess.CalledProcessError(1, command)
        return run(command, **kwargs)

    command = [sys.executable, "-I", "-c", "from pathlib import Path; Path('result.txt').touch()"]
    monkeypatch.setattr(subprocess, "run", fail_bundle)
    NamedRun(root, within=tmp_path).supervise(lambda _launch: MemberCommand("codex", command, os.environ.copy()))
    assert (repo / "result.txt").is_file()
    assert (root / "keep-checkout").is_file()
    assert not list(tmp_path.glob(f"commit-{root.name}-*"))
    result = root / "result"
    assert json.loads((result / "result.json").read_text(encoding="utf-8"))["exit"] == 1
    assert f"Copy the files out of {repo} without running Git there." in (result / "supervisor-error.txt").read_text(encoding="utf-8")


def sealed_result(tmp_path: Path, *, code: int, hit: str | None = None, stopped: bool = False) -> dict[str, object]:
    # The member's branch exists but the admitted commit is not in its history, so packaging fails.
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "-c", "user.name=a", "-c", "user.email=a@example.com", "commit", "-q", "--allow-empty", "-m", "member")
    git(repo, "branch", "-f", "legion-result")
    _seal(tmp_path, code=code, hit=hit, stopped=stopped, admitted=UNKNOWN_COMMIT)
    assert (tmp_path / "result" / "stderr.tail").read_text(encoding="utf-8") == "could not package the result commits\n"
    return json.loads((tmp_path / "result" / "result.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("code", "hit", "stopped", "expected"),
    [(0, None, False, 1), (3, None, False, 3), (0, "2030-01-01T00:00:00+00:00", False, 0), (0, None, True, 0)],
    ids=["success becomes failure", "member failure kept", "usage limit kept", "stopped kept"],
)
def test_failed_packaging_fails_only_an_otherwise_successful_build(tmp_path: Path, code: int, hit: str | None, stopped: bool, expected: int) -> None:
    manifest = sealed_result(tmp_path, code=code, hit=hit, stopped=stopped)
    assert manifest["exit"] == expected
    assert manifest["hit"] == hit
