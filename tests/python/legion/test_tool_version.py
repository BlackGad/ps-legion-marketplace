import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from test_hook_commands import posix_shells

from legion.core._plugin import PLUGIN_ROOT
from legion.core._run import (
    RunResult,
    run_command,
)
from legion.services.dispatch import _tool_version
from legion.services.dispatch._security import SecurityError


def test_packaged_image_definitions() -> None:
    base = (PLUGIN_ROOT / "containment/Dockerfile.base").read_text(encoding="utf-8")
    requirements, image, *_ = base.splitlines()
    for name in ("glibc Linux", "Git", "CA certificates", "POSIX shell", "GNU timeout", "useradd", "UID 1000"):
        assert name in requirements
    assert re.fullmatch(r"FROM [^@]+@sha256:[0-9a-f]{64}", image)
    installers = {
        "claude": ("https://claude.ai/install.sh", 'bash /tmp/install.sh "${TOOL_VERSION:-latest}"'),
        "codex": ("https://github.com/openai/codex/releases/", "download/rust-v${TOOL_VERSION}", "latest/download", "unknown-linux-musl", "aarch64", "x86_64"),
    }
    for tool, inputs in installers.items():
        definition = (PLUGIN_ROOT / f"skills/legion-{tool}/Dockerfile").read_text(encoding="utf-8")
        assert definition.startswith("ARG BASE_IMAGE\nFROM ${BASE_IMAGE}")
        assert "ARG TOOL_VERSION" in definition
        assert "${TOOL_VERSION:-latest}" in definition
        assert all(value in definition for value in inputs)
        assert "/opt/legion-tool/" in definition
    fixed = (PLUGIN_ROOT / "containment/Dockerfile").read_text(encoding="utf-8")
    assert "uv python install" in fixed
    assert "UV_PYTHON_INSTALL_DIR=/opt/legion/python" in fixed
    assert "--uid 1000 member" in fixed
    assert fixed.index("USER member") < fixed.index('"verify-tool"')


@pytest.mark.integration
def test_posix_base_check_accepts_seven_prerequisites_and_reports_missing_names(tmp_path: Path) -> None:
    check = PLUGIN_ROOT / "containment/check.sh"
    (tmp_path / "check.sh").write_text(check.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
    (tmp_path / "certs.pem").write_text("-----BEGIN CERTIFICATE-----\n", encoding="utf-8", newline="\n")
    tools = tmp_path / "bin"
    tools.mkdir()
    commands = {
        "uname": "echo Linux",
        "getconf": "echo glibc 2.39",
        "git": "exit 0",
        "timeout": "echo 'timeout (GNU coreutils) 9'",
        "useradd": "exit 9",
        "getent": "exit 2",
    }
    for name, command in commands.items():
        path = tools / name
        path.write_text(f"#!/bin/sh\n{command}\n", encoding="utf-8", newline="\n")
        path.chmod(0o755)
    shell = posix_shells()["sh"]
    args = [str(shell), "-c", "PATH=./bin SSL_CERT_FILE=./certs.pem /bin/sh -e ./check.sh base"]
    success = subprocess.run(args, cwd=tmp_path, capture_output=True, text=True, timeout=15, check=False)
    assert (success.returncode, success.stdout, success.stderr) == (0, "", "")
    for name in ("git", "useradd"):
        (tools / name).unlink()
    (tools / "getent").write_text("#!/bin/sh\necho private; exit 0\n", encoding="utf-8", newline="\n")
    failure = subprocess.run(args, cwd=tmp_path, capture_output=True, text=True, timeout=15, check=False)
    assert (failure.returncode, failure.stdout.strip(), failure.stderr) == (1, "Git, useradd, free UID 1000", "")


@pytest.mark.integration
def test_bounded_probe_stops_excess_output() -> None:
    script = "import sys; print('x' * 513, flush=True); sys.stderr.write('private')"
    result = run_command(sys.executable, ["-c", script], 5, stdout_limit=512)
    assert (result.exit_code, result.output, result.error, result.timed_out) == (-1, "", "", False)


@pytest.mark.parametrize(
    ("tool", "output", "version"),
    [("claude", "2.1.89 (Claude Code)\n", "2.1.89"), ("codex", "codex-cli 0.175.0-alpha.2\n", "0.175.0-alpha.2")],
)
def test_exact_native_version_is_cached_until_binary_changes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, output: str, version: str) -> None:
    program = tmp_path / (tool + (".exe" if os.name == "nt" else ""))
    program.write_bytes(b"MZ" + b"\0" * 2**20 if os.name == "nt" else b"\x7fELF" + b"\0" * 2**20)
    program.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "real-login"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "real-login"))
    calls = []

    def run(command: str, args: list[str], timeout: float, env: dict[str, str], cwd: Path, *, stdout_limit: int) -> RunResult:
        assert Path(command) == program
        assert args == ["--version"]
        assert 0 < timeout <= 10
        assert 0 < stdout_limit <= 512
        assert Path(env["CODEX_HOME"]) == Path(env["CLAUDE_CONFIG_DIR"]) == cwd
        assert cwd != tmp_path / "real-login"
        calls.append(command)
        return RunResult(exit_code=0, output=output, error="", timed_out=False)

    monkeypatch.setattr(_tool_version, "run_command", run)
    assert _tool_version.host_tool_version(tool) == version
    assert _tool_version.host_tool_version(tool) == version
    assert len(calls) == 1
    with program.open("ab") as stream:
        stream.write(b"updated")
    assert _tool_version.host_tool_version(tool) == version
    assert len(calls) == 2


def test_unchanged_shim_reads_the_new_backing_version(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    shim = tmp_path / ("codex.cmd" if os.name == "nt" else "codex")
    shim.write_text("shim", encoding="utf-8")
    shim.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    target = tmp_path / "shim-target"
    target.write_text("codex-cli 1.2.3", encoding="utf-8")
    monkeypatch.setattr(
        _tool_version,
        "run_command",
        lambda *_args, **_kwargs: RunResult(exit_code=0, output=target.read_text(encoding="utf-8"), error="", timed_out=False),
    )
    assert _tool_version.host_tool_version("codex") == "1.2.3"
    target.write_text("codex-cli 1.2.4", encoding="utf-8")
    assert _tool_version.host_tool_version("codex") == "1.2.4"


@pytest.mark.parametrize(
    ("code", "output", "timed_out"),
    [(1, "codex-cli 1.2.3", False), (0, "codex-cli 1.2.3/other", False), (0, "codex-cli 1.2.3\nlogin", False), (0, " " * 4096 + "codex-cli 1.2.3", False), (-1, "", True)],
)
def test_present_broken_tool_refuses(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int, output: str, timed_out: bool) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    assert _tool_version.host_tool_version("codex") is None
    program = tmp_path / ("codex.exe" if os.name == "nt" else "codex")
    program.touch()
    program.chmod(0o755)
    monkeypatch.setattr(_tool_version, "run_command", lambda *_args, **_kwargs: RunResult(exit_code=code, output=output, error="private", timed_out=timed_out))
    with pytest.raises(SecurityError, match=r"^Could not read the installed codex version; check its local installation\.$"):
        _tool_version.host_tool_version("codex")
