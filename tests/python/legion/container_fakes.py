# A fake docker and devcontainer on PATH for the Contained tests; nothing here talks to a real daemon.

import json
import shlex
import shutil
import stat
import sys
from pathlib import Path

import pytest
from launcher_fakes import only_on_path

FAKE_DOCKER = Path(__file__).with_name("docker_fake.py")
SAFE_IMAGE = {
    "Id": "sha256:" + "cd" * 32,
    "Os": "linux",
    "Architecture": "amd64",
    "Config": {"User": "member", "WorkingDir": "/work", "Volumes": None, "Healthcheck": {"Test": ["NONE"]}, "Labels": {"devcontainer.metadata": json.dumps([{"remoteUser": "member"}])}},
}


def _script(folder: Path, name: str, target: Path, state: Path) -> None:
    if sys.platform == "win32":
        path = folder / f"{name}.cmd"
        path.write_text(f'@echo off\r\nset "FAKE_STATE={state}"\r\n"{sys.executable}" "{target}" {name} %*\r\nexit /b %ERRORLEVEL%\r\n', encoding="utf-8")
    else:
        path = folder / name
        path.write_text(f'#!/bin/sh\nexport FAKE_STATE={shlex.quote(str(state))}\nexec {shlex.quote(sys.executable)} {shlex.quote(str(target))} {name} "$@"\n', encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)


class Containers:
    # The fake tools keep their call log, image, endpoint and running containers in one folder.
    def __init__(self, folder: Path) -> None:
        self.state = folder / "state"
        self.state.mkdir(parents=True)
        (self.state / "images").mkdir()
        self.bin = folder / "bin"
        self.bin.mkdir()
        (self.state / "image.json").write_text(json.dumps(SAFE_IMAGE), encoding="utf-8")
        for name in ("docker", "devcontainer"):
            _script(self.bin, name, FAKE_DOCKER, self.state)

    def calls(self) -> list[list[str]]:
        log = self.state / "calls.jsonl"
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []

    def builds(self) -> list[list[str]]:
        return [call for call in self.calls() if call[0] == "docker" and "build" in call[1:4]]

    def set_image(self, **config: object) -> None:
        image = {**SAFE_IMAGE, "Config": {**SAFE_IMAGE["Config"], **config}}
        data = json.dumps(image)
        (self.state / "image.json").write_text(data, encoding="utf-8")
        built = self.state / "images" / str(image["Id"]).replace(":", "-")
        if built.is_file():
            built.write_text(data, encoding="utf-8")

    def set_endpoint(self, endpoint: str) -> None:
        (self.state / "endpoint").write_text(endpoint, encoding="utf-8")

    def fail_build(self) -> None:
        (self.state / "fail-build").touch()

    def remove(self, name: str) -> None:
        next(self.bin.glob(f"{name}*")).unlink()

    def on_path(self, monkeypatch: pytest.MonkeyPatch) -> None:
        git = shutil.which("git")
        assert git is not None
        if sys.platform == "win32":
            program = Path(git)
            # Git for Windows needs its bundled sh when fetching a private clone.
            shell = next((parent / "usr/bin" for parent in program.parents if (parent / "usr/bin/sh.exe").is_file()), program.parent)
            only_on_path(monkeypatch, self.bin, program.parent, shell)
        else:
            program = self.bin / "git"
            if not program.exists():
                program.symlink_to(Path(git).resolve())
            only_on_path(monkeypatch, self.bin)
        monkeypatch.delenv("DOCKER_HOST", raising=False)
        monkeypatch.delenv("DOCKER_CONTEXT", raising=False)
