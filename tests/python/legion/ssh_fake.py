# A fake ssh on PATH: it answers `ssh -G` from a fixture config and runs each remote command line in a fake worker home.
# The shim is `python ssh_fake.py <state folder> <ssh arguments>`; the Workers class sets it up for a test.

import json
import os
import re
import shlex
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
FIXED = [
    "BatchMode=yes",
    "StrictHostKeyChecking=yes",
    "UpdateHostKeys=no",
    "ForwardAgent=no",
    "ForwardX11=no",
    "ClearAllForwardings=yes",
    "GSSAPIDelegateCredentials=no",
    "ControlMaster=no",
    "ControlPath=none",
    "PermitLocalCommand=no",
    "RemoteCommand=none",
    "RequestTTY={}",
    "ConnectTimeout=15",
    "ServerAliveInterval=15",
    "ServerAliveCountMax=4",
]
# What `ssh -G` prints for a host with no special settings.
BASE_CONFIG = ["hostname example.invalid", "batchmode no", "controlmaster false", "forwardx11 no", "forwardagent no", "permitlocalcommand no", "requesttty auto", "updatehostkeys true"]
ECHO_LEGION = "import json, sys\nprint(json.dumps(sys.argv[1:]))\n"
REJECTED = 2


def sshd_environment(home: Path, bin: Path) -> dict[str, str]:
    # The environment of a login shell on the worker: nothing from the caller.
    if sys.platform == "win32":
        system = os.environ["SYSTEMROOT"]
        return {"PATH": os.pathsep.join([str(bin), rf"{system}\System32", system]), "USERPROFILE": str(home), "SYSTEMROOT": system}
    return {"PATH": os.pathsep.join([str(bin), "/usr/bin", "/bin"]), "HOME": str(home)}


def run_line(words: list[str], home: Path, bin: Path, stdin: bytes) -> subprocess.CompletedProcess[bytes]:
    line = " ".join(words)
    shell = ["cmd", "/c", line] if sys.platform == "win32" else ["/bin/sh", "-c", line]
    return subprocess.run(shell, input=stdin, capture_output=True, env=sshd_environment(home, bin), cwd=home, check=False)


def main(state: Path, args: list[str]) -> int:
    with (state / "calls.jsonl").open("a", encoding="utf-8") as log:
        print(json.dumps({"argv": args, "env": dict(os.environ)}), file=log)
    if "-G" in args:
        alias = args[-1]
        assert args == ["-G", "--", alias], args
        config = state / "config" / f"{alias}.txt"
        print("\n".join([*BASE_CONFIG, *(config.read_text(encoding="utf-8").splitlines() if config.exists() else [])]))
        return 0
    separator = args.index("--")
    interactive = args[0] == "-t"
    expected = ["-t" if interactive else "-T"] + [item for option in FIXED for item in ("-o", option.format("force" if interactive else "no"))]
    if args[:separator] != expected:
        print("fake ssh: unexpected options", file=sys.stderr)
        return REJECTED
    alias, *words = args[separator + 1 :]
    # `legion _remote` are the two fixed words; the alias, the verb and every operand are plain words.
    if words[:2] != ["legion", "_remote"] or not all(WORD.fullmatch(word) for word in [alias, *words[2:]]):
        print("fake ssh: operand is not a plain word", file=sys.stderr)
        return REJECTED
    verb = words[2]
    if (state / f"untrusted-{alias}").exists():
        print("Host key verification failed.", file=sys.stderr)
        return 255
    if (state / f"down-{alias}").exists():
        print(f"ssh: connect to host {alias} port 22: Connection refused", file=sys.stderr)
        return 255
    if (state / f"drop-request-{verb}").exists():
        return 255
    extra = state / f"stderr-{alias}.txt"
    if extra.exists():
        sys.stderr.write(extra.read_text(encoding="utf-8"))
    home = state / "workers" / alias / "home"
    result = run_line(words, home, state / "workers" / alias / "bin", sys.stdin.buffer.read())
    sys.stderr.buffer.write(result.stderr)
    if (state / f"drop-reply-{verb}").exists():
        return 255
    sys.stdout.buffer.write(result.stdout)
    return result.returncode


class Workers:
    # The fake ssh keeps its call log, fixture configs, markers and one home per worker alias in one folder.
    def __init__(self, folder: Path) -> None:
        self.state = folder / "ssh-state"
        self.bin = folder / "ssh-bin"
        (self.state / "config").mkdir(parents=True)
        self.bin.mkdir()
        command = [sys.executable, str(Path(__file__)), str(self.state)]
        if sys.platform == "win32":
            (self.bin / "ssh.cmd").write_text("@echo off\r\n" + subprocess.list2cmdline(command) + " %*\r\nexit /b %ERRORLEVEL%\r\n", encoding="utf-8")
        else:
            shim = self.bin / "ssh"
            shim.write_text(f'#!/bin/sh\nexec {shlex.join(command)} "$@"\n', encoding="utf-8")
            shim.chmod(shim.stat().st_mode | stat.S_IXUSR)

    def add(self, alias: str, *, config: tuple[str, ...] = (), legion: str | None = ECHO_LEGION) -> Path:
        # The worker's `legion` runs this Python script with the verb and operands; None leaves it off the PATH.
        folder = self.state / "workers" / alias
        (folder / "home").mkdir(parents=True)
        (folder / "bin").mkdir()
        if config:
            self.configure(alias, *config)
        if legion is not None:
            script = folder / "legion.py"
            script.write_text(legion, encoding="utf-8")
            argv = [sys.executable, str(script)]
            if sys.platform == "win32":
                (folder / "bin" / "legion.cmd").write_text("@echo off\r\n" + subprocess.list2cmdline(argv) + " %*\r\nexit /b %ERRORLEVEL%\r\n", encoding="utf-8")
            else:
                program = folder / "bin" / "legion"
                program.write_text(f'#!/bin/sh\nexec {shlex.join(argv)} "$@"\n', encoding="utf-8")
                program.chmod(program.stat().st_mode | stat.S_IXUSR)
        return folder / "home"

    def configure(self, alias: str, *lines: str) -> None:
        (self.state / "config" / f"{alias}.txt").write_text("\n".join(lines), encoding="utf-8")

    def mark(self, name: str, text: str = "") -> None:
        (self.state / name).write_text(text, encoding="utf-8")

    def calls(self) -> list[dict[str, Any]]:
        log = self.state / "calls.jsonl"
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []

    def remote_calls(self) -> list[list[str]]:
        return [call["argv"] for call in self.calls() if "-G" not in call["argv"]]

    def on_path(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("PATH", str(self.bin))
        if sys.platform == "win32":
            monkeypatch.setenv("PATHEXT", ".COM;.EXE;.BAT;.CMD")


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), sys.argv[2:]))
