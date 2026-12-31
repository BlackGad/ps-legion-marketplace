import json
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import pytest
from dispatch_fakes import JOURNAL_INTENT, reserve
from launch_fakes import authorize, fixture_caller
from legion.core import _home
from legion.core._settings_models import Agent, PersonalisationSettings
from legion.services.accounts._accounts import AccountError, require_agent
from legion.services.dispatch import (
    DispatchError,
    Request,
    _journal,
    _security,
    start,
)
from legion.services.stores import Stores
from settings_fakes import settings_for


@pytest.mark.parametrize("tool", ["claude", "copilot"])
def test_folder_selection_accepts_a_container_that_has_not_signed_in(tmp_path: Path, tool: str) -> None:
    folder = tmp_path / "profile"
    folder.mkdir()
    agent = Agent.model_validate({"id": f"{tool}-box", "tool": tool, "worker": "container", "configDir": str(folder)})
    assert _security.container_folder(tmp_path, agent, settings_for(agent)) == folder.resolve()
    if tool == "copilot":
        assert _security.guest_folder(tmp_path, agent, settings_for(agent)) == folder.resolve()
    else:
        with pytest.raises(_security.SecurityError, match="file-backed login"):
            _security.guest_folder(tmp_path, agent, settings_for(agent))


@pytest.mark.parametrize("worker", ["local", "container"])
def test_container_mount_refuses_overlap_with_any_other_host_profile(tmp_path: Path, worker: str) -> None:
    profile = tmp_path / "profile"
    agent = Agent.model_validate({"id": "claude-box", "tool": "claude", "worker": "container", "configDir": str(profile)})
    other = Agent.model_validate({"id": "codex-other", "tool": "codex", "worker": worker, "configDir": str(profile / "other")})
    with pytest.raises(_security.SecurityError, match="shares its folder with account 'codex-other'"):
        _security.container_folder(tmp_path, agent, settings_for(agent, other))


def test_launch_account_must_run_locally_even_when_its_folder_is_on_the_host(tmp_path: Path) -> None:
    account = {"id": "claude-box", "tool": "claude", "worker": "container", "configDir": str(tmp_path / "profile")}
    settings = PersonalisationSettings.model_validate({"schemaVersion": 1, "agents": [account]})
    with pytest.raises(AccountError, match="runs in a local container"):
        require_agent(settings, "claude-box")


def test_changed_placement_refuses_repeat_and_resume_with_the_same_account_and_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    repo, worktree, folder = tmp_path / "repo", home / "wt", home / "profile"
    worktree.mkdir(parents=True)
    (repo / ".legion").mkdir(parents=True)
    authorize(repo, monkeypatch, home=home)
    settings = _home.settings_path(home)
    settings.parent.mkdir(parents=True)
    account = {"id": "claude-a", "tool": "claude", "configDir": str(folder), "worker": "container"}
    settings.write_text(json.dumps({"schemaVersion": 1, "agents": [account]}), encoding="utf-8")

    # The existing receipt has the same tool and profile, but ran locally before the account changed.
    fingerprint = ["claude", None, os.path.normcase(str(folder.resolve()))]
    assert reserve(home, "earlier", repo=repo, launch={"worker": "local", "fingerprint": fingerprint})
    assert _journal.claim(home, "earlier", 123, time.time())
    assert _journal.finish(home, "earlier", 123, "done", exit_code=0, session_id="f" * 32)
    with closing(sqlite3.connect(_home.dispatch_journal(home))) as db, db:
        db.execute("UPDATE dispatches SET worktree_key = ?", (os.path.normcase(str(worktree.resolve())),))

    request = Request.model_validate(
        {
            "id": "earlier",
            "repo": str(repo),
            "worktree": str(worktree),
            "brief": str(worktree / ".legion/temp/brief.md"),
            "report": str(worktree / ".legion/temp/report.md"),
            "account": "claude-a",
            "intent": JOURNAL_INTENT,
            "kind": "build",
            "task": "Task 4 · Journal",
        }
    )
    with pytest.raises(DispatchError, match="exists with other inputs"):
        start(Stores(home), request, fixture_caller(home))
    with pytest.raises(DispatchError, match="same account, worker and worktree"):
        start(Stores(home), request.model_copy(update={"id": "next", "resume": "earlier"}), fixture_caller(home))
