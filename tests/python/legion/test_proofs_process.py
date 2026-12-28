# The three proofs against a real service, hook process and tools server.
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from launcher_fakes import WINDOWS
from legion.reports import _proofs
from legion.services.status._models import Proof
from test_service_host_process import python_executable, running_host, service_env

pytestmark = pytest.mark.integration

__all__ = ["service_env"]

WORKING = [Proof(name=name, works=True) for name in ("Post", "Start hook", "Legion's tools")]


# The installed command: a `legion` in uv's tool folder and on PATH that runs this checkout.
def install_command(folder: Path) -> Path:
    folder.mkdir()
    if WINDOWS:
        (folder / "legion.cmd").write_text(f'@"{sys.executable}" -m legion.cli %*\n', encoding="utf-8")
    else:
        command = folder / "legion"
        command.write_text(f'#!/bin/sh\nexec "{sys.executable}" -m legion.cli "$@"\n', encoding="utf-8")
        command.chmod(0o755)
    return folder


def proof_env(env: dict[str, str], home: Path) -> dict[str, str]:
    command = install_command(home / "command")
    return env | {"UV_CACHE_DIR": os.environ["UV_CACHE_DIR"], "UV_TOOL_BIN_DIR": str(command), "PATH": os.pathsep.join([str(command), os.environ["PATH"]])}


def status_test(env: dict[str, str], cwd: Path) -> list[Proof]:
    command = [python_executable(), "-m", "legion.cli", "status", "--test", "--json"]
    result = subprocess.run(command, env=env, cwd=cwd, capture_output=True, text=True, encoding="utf-8", timeout=150, check=True)
    return [Proof.model_validate(item) for item in json.loads(result.stdout)["data"]["proofs"]]


def test_every_proof_works_against_a_running_service(service_env: dict[str, str], tmp_path: Path) -> None:
    env = proof_env(service_env, tmp_path)
    with running_host(env):
        assert status_test(env, tmp_path) == WORKING


def test_the_hook_and_tools_proofs_run_no_code_from_the_callers_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    command = install_command(tmp_path / "command")
    # A folder that holds its own `legion` package, which the working folder and the import path both reach.
    project = tmp_path / "project"
    (project / "legion").mkdir(parents=True)
    (project / "legion/__init__.py").write_text(f"open({str(tmp_path / 'ran')!r}, 'a').close()\n", encoding="utf-8")
    monkeypatch.chdir(project)
    monkeypatch.setenv("PATH", os.pathsep.join([str(command), os.environ["PATH"]]))
    monkeypatch.setenv("PYTHONPATH", str(project))
    monkeypatch.setenv("UV_TOOL_BIN_DIR", str(command))
    assert [_proofs.hook_proof("legion"), _proofs.tools_proof("legion")] == WORKING[1:]
    assert not (tmp_path / "ran").exists()


def test_the_tools_proof_ends_at_its_time_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    command = install_command(tmp_path / "command")
    monkeypatch.setenv("PATH", os.pathsep.join([str(command), os.environ["PATH"]]))
    monkeypatch.setenv("UV_TOOL_BIN_DIR", str(command))
    monkeypatch.setattr(_proofs, "TOOLS_SECONDS", 0.01)
    assert _proofs.tools_proof("legion") == Proof(name="Legion's tools", works=False, problem="It did not answer in time", fix="Try again with `legion status --test`")


def test_the_tools_proof_runs_the_installed_launcher_and_names_another_first_on_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    installed = install_command(tmp_path / "installed")
    other = tmp_path / "other"
    other.mkdir()
    # A launcher that would fail the proof if it ran.
    shadow = other / ("legion.cmd" if WINDOWS else "legion")
    shadow.write_text("@exit /b 1\n" if WINDOWS else "#!/bin/sh\nexit 1\n", encoding="utf-8")
    shadow.chmod(0o755)
    monkeypatch.setenv("UV_TOOL_BIN_DIR", str(installed))
    monkeypatch.setenv("PATH", os.pathsep.join([str(other), str(installed), os.environ["PATH"]]))
    proof = _proofs.tools_proof("legion")
    assert _proofs.proof_line(proof) == "Legion's tools: works. Another `legion` comes first on PATH, so a terminal may run that one."
