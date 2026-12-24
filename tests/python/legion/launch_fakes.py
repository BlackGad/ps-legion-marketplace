from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from legion.core._home import repo_key, run_folder
from legion.core._launch_record import (
    GuardianLaunch,
    LAUNCH_ID,
    launch_path,
    read_guardian_launch,
)
from legion.core._launch_writer import publish_launch
from legion.core._place import find_place
from legion.services.context._context import overseer_pack
from legion.services.guardians._guardian import Guardian
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.sessions._reads import Reads
from legion.services.sessions._session_store import SessionStore
from legion.services.stores import Stores

if TYPE_CHECKING:
    from legion.services.launch._plan import LaunchPlan


def seed_guardian(home: Path, identifier: str, profile: str) -> Path:
    return GuardianStore(home).create_guardian(Guardian(identifier, identifier, ["developer"]), profile)


def write_guardian_registration(home: Path, repo: Path, *, pid: int, tool: str, account: str, launch_id: str, guardian: str) -> Path:
    # These fixtures also model dead or mismatched PIDs that registered() cannot create.
    path = run_folder(home) / f"{pid}.pid"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{pid}\n{tool}\n{account}\n{launch_id}\n{guardian}\n{repo_key(repo)}", encoding="utf-8")
    return path


def register_launch(home: Path, tool: str = "claude", account: str = "owner", *, repo: Path | None = None, guardian: str = "fixture-guardian", session: bool = False) -> str:
    launch_id = uuid4().hex
    folder = run_folder(home)
    folder.mkdir(parents=True, exist_ok=True)
    receipt = {"tool": tool, "account": account, "launchId": launch_id}
    if guardian:
        receipt.update(guardian=guardian, repo=str((repo or home).resolve()))
        if session:
            record = SessionStore(home).create_session(guardian, tool, account, repo or home)
            receipt.update(sessionId=record.id, conversationId=record.conversations[0].id)
    (folder / f"{launch_id}.launch").write_text(json.dumps(receipt), encoding="utf-8")
    return launch_id


def authorize(repo: Path, monkeypatch: pytest.MonkeyPatch, letter: str = "a", *, home: Path | None = None) -> None:
    home = home or repo.parent
    launch_id = letter * 32
    guardian, account = f"guardian-{letter}", f"codex-{letter}"
    session = SessionStore(home).create_session(guardian, "codex", account, repo)
    publish_launch(
        launch_path(home, launch_id), GuardianLaunch("codex", account, launch_id, guardian=guardian, repo=repo, channel="", session_id=session.id, conversation_id=session.conversations[0].id)
    )
    if repo.is_dir():
        read_contexts(home, launch_id)
    monkeypatch.setenv("LEGION_LAUNCH_ID", launch_id)


def fixture_caller(home: Path) -> GuardianLaunch | None:
    return read_guardian_launch(home, os.environ.get(LAUNCH_ID, ""))


def read_contexts(home: Path, launch_id: str) -> None:
    launch = read_guardian_launch(home, launch_id)
    assert launch is not None
    place = find_place(launch.repo, home)
    reads = Reads(SessionStore(home), launch)
    reads.record("", overseer_pack(Stores(home), launch).read_tag, reads.generation)
    reads.record(place.key, overseer_pack(Stores(home), launch, place).read_tag, reads.generation)


# A member cannot run `legion run`; Legion starts a member through this function, so member tests call it the same way.
ACCOUNT_RUNNER = (
    "import sys; from pathlib import Path; from legion.core import _home; from legion.services.accounts._launch import run_account; "
    "sys.exit(run_account(sys.argv[2], sys.argv[3:], _home.legion_home(Path(sys.argv[1]))))"
)


def launch_payload(launch: LaunchPlan) -> str:
    return json.dumps(asdict(launch) | {"folder": str(launch.folder)})


def start_prepared(repo: Path, home: Path, launch: LaunchPlan) -> subprocess.Popen[str]:
    launcher = (
        "import json, sys\n"
        "from pathlib import Path\n"
        "from legion.services.launch import _start\n"
        "from legion.services.guardians._guardian import Guardian\n"
        "from legion.services.guardians._overseer_error import OverseerError\n"
        "from legion.services.stores import Stores\n"
        "from legion.services.launch._plan import LaunchPlan\n"
        "values = json.loads(sys.argv[2])\n"
        "values['folder'] = Path(values['folder'])\n"
        "if values['identity'] is not None: values['identity'] = Guardian(**values['identity'])\n"
        "home = Path(sys.argv[3])\n"
        "try: code = _start.start_launch(LaunchPlan(**values), stores=Stores(home))\n"
        "except (OverseerError, OSError, ValueError) as error: sys.exit(str(error))\n"
        "sys.exit(code)\n"
    )
    return subprocess.Popen(
        [sys.executable, "-c", launcher, str(repo), launch_payload(launch), str(home)],
        cwd=repo,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
