# The three proofs against a real service, hook process and tools server.
import json
import os
import subprocess
from pathlib import Path

import pytest
from legion.reports import _proofs
from legion.services.status._models import Proof
from post_fixtures import open_test_post
from test_service_host_process import python_executable, running_host, service_env

pytestmark = pytest.mark.integration

__all__ = ["service_env"]


def status_test(env: dict[str, str]) -> list[Proof]:
    result = subprocess.run([python_executable(), "-m", "legion.cli", "status", "--test", "--json"], env=env, capture_output=True, text=True, encoding="utf-8", timeout=150, check=True)
    return [Proof.model_validate(item) for item in json.loads(result.stdout)["data"]["proofs"]]


def test_every_proof_works_and_leaves_no_letter(service_env: dict[str, str], tmp_path: Path) -> None:
    env = service_env | {name: os.environ[name] for name in ("PATH", "UV_CACHE_DIR")}
    with running_host(env):
        proofs = status_test(env)
    assert proofs == [Proof(name=name, works=True) for name in ("Post", "Start hook", "Legion's tools")]
    with open_test_post(tmp_path, session_exists=lambda _: True) as post, post.index.connection() as db:
        assert db.execute("SELECT count(*) FROM letters").fetchone()[0] == 0


def test_a_stopped_service_and_a_missing_uv_say_what_to_do(service_env: dict[str, str], tmp_path: Path) -> None:
    env = service_env | {"PATH": str(tmp_path)}
    post, hook, tools = status_test(env)
    assert (post.works, post.problem) == (False, "The Legion service is not running")
    assert (hook.works, hook.problem) == (False, "uv was not found")
    assert post.fix == hook.fix
    assert str(post.fix).endswith("install`")
    assert tools.works


def test_the_tools_proof_ends_at_its_time_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_proofs, "TOOLS_SECONDS", 0.01)
    tools = _proofs.run_proofs(tmp_path, "legion")[2]
    assert (tools.works, tools.problem) == (False, "It did not answer in time")
