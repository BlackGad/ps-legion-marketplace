# A fake ssh on PATH: it answers `ssh -G` from a fixture config and runs each remote command line in a fake worker home.
# The shim is `python ssh_fake.py <state folder> <ssh arguments>`; the Workers class sets it up for a test.

import ctypes
import io
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import zipfile
from ctypes import wintypes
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
# What `ssh -G` prints for a host with no special settings, before the command-line options are applied.
BASE_CONFIG = ["hostname example.invalid", "batchmode no", "controlmaster false", "forwardx11 no", "forwardagent no", "permitlocalcommand no", "requesttty auto"]
FORWARDINGS = ("localforward", "remoteforward", "dynamicforward")
# What ssh prints for a value given with -o: yes and no read as true and false for these, and `none` prints nothing.
BOOLEAN_NAMES = ("controlmaster", "updatehostkeys", "requesttty")
OMITTED_WHEN_NONE = ("controlpath", "remotecommand")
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


def expected_options(interactive: bool) -> list[str]:
    return ["-t" if interactive else "-T"] + [item for option in FIXED for item in ("-o", option.format("force" if interactive else "no"))]


def effective_config(state: Path, alias: str, options: list[str]) -> list[str]:
    # The lines ssh -G prints: the config with the command-line options on top. A marker makes the fake ignore them.
    config = state / "config" / f"{alias}.txt"
    lines = [*BASE_CONFIG, *(config.read_text(encoding="utf-8").splitlines() if config.exists() else [])]
    if (state / "ignore-overrides").exists():
        return lines
    given = {name.lower(): value.lower() for name, value in (option.split("=", 1) for option in options[1::2])}
    lines = [line for line in lines if line.split(" ", 1)[0].lower() not in given]
    if given.get("clearallforwardings") == "yes":
        lines = [line for line in lines if line.split(" ", 1)[0].lower() not in FORWARDINGS]
    for name, value in given.items():
        if value == "none" and name in OMITTED_WHEN_NONE:
            continue
        shown = {"yes": "true", "no": "false", "force": "true"}.get(value, value) if name in BOOLEAN_NAMES else value
        lines.append(f"{name} {shown}")
    return lines


def main(state: Path, args: list[str]) -> int:
    with (state / "calls.jsonl").open("a", encoding="utf-8") as log:
        print(json.dumps({"argv": args, "env": dict(os.environ)}), file=log)
    separator = args.index("--")
    if args[0] == "-G":
        if args[1:separator] != expected_options(False):
            print("fake ssh: -G without the fixed options", file=sys.stderr)
            return REJECTED
        print("\n".join(effective_config(state, args[separator + 1], args[2:separator])))
        return 0
    interactive = args[0] == "-t"
    if args[:separator] != expected_options(interactive):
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
    if verb == "result" and (extra_size := state / "extra-result-bytes").exists():
        remaining = int(extra_size.read_text(encoding="ascii"))
        chunk = bytes(1024 * 1024)
        while remaining > 0:
            sys.stdout.buffer.write(chunk[:remaining])
            remaining -= len(chunk)
    return result.returncode


def windows_executable(target: Path, command: list[str]) -> None:
    # A real .exe: the environment's own script launcher with its embedded script replaced, so no batch file runs through cmd.exe.
    if sys.platform != "win32":
        raise RuntimeError("only Windows needs an executable stand-in")
    launcher = Path(sys.executable).with_name("legion.exe")
    shutil.copy(launcher, target)
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("__main__.py", f"import runpy, sys\nsys.argv = {command[1:]!r} + sys.argv[1:]\nrunpy.run_path({command[1]!r}, run_name='__main__')\n")
    payload = archive.getvalue()
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    rcdata, name = 10, "UV_SCRIPT_DATA"
    kernel.LoadLibraryExW.restype = wintypes.HMODULE
    kernel.LoadLibraryExW.argtypes = [wintypes.LPCWSTR, wintypes.HANDLE, wintypes.DWORD]
    kernel.FreeLibrary.argtypes = [wintypes.HMODULE]
    enumerate_languages = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMODULE, ctypes.c_void_p, ctypes.c_void_p, wintypes.WORD, ctypes.c_void_p)
    kernel.EnumResourceLanguagesW.argtypes = [wintypes.HMODULE, ctypes.c_void_p, ctypes.c_wchar_p, enumerate_languages, ctypes.c_void_p]
    languages: list[int] = []

    def collect(_module: int, _type: int, _name: int, language: int, _parameter: int) -> bool:
        languages.append(language)
        return True

    loaded = kernel.LoadLibraryExW(str(target), None, 0x2)
    kernel.EnumResourceLanguagesW(loaded, rcdata, name, enumerate_languages(collect), None)
    kernel.FreeLibrary(loaded)
    kernel.BeginUpdateResourceW.restype = wintypes.HANDLE
    kernel.BeginUpdateResourceW.argtypes = [wintypes.LPCWSTR, wintypes.BOOL]
    kernel.UpdateResourceW.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_wchar_p, wintypes.WORD, ctypes.c_void_p, wintypes.DWORD]
    kernel.EndUpdateResourceW.argtypes = [wintypes.HANDLE, wintypes.BOOL]
    update = kernel.BeginUpdateResourceW(str(target), False)
    assert update, ctypes.get_last_error()
    assert kernel.UpdateResourceW(update, rcdata, name, languages[0], payload, len(payload)), ctypes.get_last_error()
    assert kernel.EndUpdateResourceW(update, False), ctypes.get_last_error()


class Workers:
    # The fake ssh keeps its call log, fixture configs, markers and one home per worker alias in one folder.
    def __init__(self, folder: Path) -> None:
        self.state = folder / "ssh-state"
        self.bin = folder / "ssh-bin"
        (self.state / "config").mkdir(parents=True)
        self.bin.mkdir()
        command = [sys.executable, str(Path(__file__)), str(self.state)]
        if sys.platform == "win32":
            windows_executable(self.bin / "ssh.exe", command)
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
