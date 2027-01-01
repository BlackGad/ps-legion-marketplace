# Build and verify one named base on the selected local Docker engine.

import io
import os
import re
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, IO

from legion.core import _files
from legion.core._run import RunResult
from legion.services.dispatch import _contained
from legion.services.dispatch._security import SecurityError

if TYPE_CHECKING:
    from legion.services.dispatch.container_environments import SourceSnapshot

_HOST_KEYS = frozenset({"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "TMPDIR", "XDG_RUNTIME_DIR"})
_DOCKER_KEYS = frozenset({"DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG", "DOCKER_CERT_PATH", "DOCKER_TLS", "DOCKER_TLS_VERIFY", "DOCKER_API_VERSION"})
_ENGINE_UNAVAILABLE = "the Contained Docker engine is unavailable; start Docker and make sure this login can access its socket"
_MISSING = frozenset({"glibc Linux", "Git", "CA certificates", "POSIX shell", "GNU timeout", "useradd", "free UID 1000"})


class EngineNotRunningError(SecurityError):
    pass


def host_environment() -> dict[str, str]:
    return {key: os.environ[key] for key in _HOST_KEYS if key in os.environ}


def docker_client_environment() -> dict[str, str]:
    env = {**host_environment(), **{key: os.environ[key] for key in _DOCKER_KEYS if key in os.environ}}
    # Docker Desktop uses ProgramFiles to locate its bundled Buildx plugin on Windows.
    if sys.platform == "win32" and "PROGRAMFILES" in os.environ:
        env["PROGRAMFILES"] = os.environ["PROGRAMFILES"]
    return env


class BaseEngine:
    def __init__(self, *, endpoint: str | None = None, timeout: int | None = None) -> None:
        self.docker = _contained.required_program("docker")
        env = docker_client_environment()
        self.endpoint = _contained.selected_local_endpoint(self.docker, env=env, timeout=timeout) if endpoint is None else endpoint
        if not self.endpoint.isprintable():
            raise SecurityError("Select a local Docker context with a valid socket address")
        env.pop("DOCKER_CONTEXT", None)
        self.env = {**env, "DOCKER_HOST": self.endpoint}
        result = self.run("info", "--format", "{{.OSType}} {{.Architecture}} {{.ID}}", timeout=timeout)
        if result.exit_code:
            if result.error.strip().lower().rstrip(".") in {"the docker daemon is not running", "docker daemon is not running"}:
                raise EngineNotRunningError("Start Docker to make the container engine available")
            raise SecurityError("Check that Docker is running and this login can access its socket")
        info = result.output.split()
        if info and info[0] == "windows":
            raise SecurityError("Docker is running Windows containers; switch Docker Desktop to Linux containers.")
        if len(info) != 3 or info[0] != "linux" or not re.fullmatch(r"[A-Za-z0-9._:-]+", info[2]):
            raise SecurityError("Check Docker's engine information for a valid Linux engine")
        arch = {"x86_64": "amd64", "aarch64": "arm64"}.get(info[1], info[1])
        if not re.fullmatch(r"[a-z0-9_]+", arch):
            raise SecurityError("Check Docker's engine information for a valid Linux architecture")
        self.platform = f"linux/{arch}"
        self.id = info[2]

    def run(self, *args: str, timeout: int | None = None, env: dict[str, str] | None = None, stdin: IO[bytes] | None = None, cwd: Path | None = None) -> RunResult:
        return _contained.run(
            _contained.docker_command(self.docker, self.endpoint, *args), _contained.CHECK_SECONDS if timeout is None else timeout, env=self.env if env is None else env, stdin=stdin, cwd=cwd
        )

    def require_same_engine(self) -> None:
        result = self.run("info", "--format", "{{.ID}}")
        if result.exit_code or result.output.strip() != self.id:
            raise SecurityError(_ENGINE_UNAVAILABLE)

    def inspect(self, image: str) -> dict[str, object] | None:
        result = _contained.inspect_image(self.docker, self.endpoint, image, self.env)
        if result is None or result.get("Os") != "linux" or result.get("Architecture") != self.platform.split("/")[1]:
            return None
        id = result.get("Id")
        return result if isinstance(id, str) and _contained.IMAGE_ID.fullmatch(id) else None

    def build(self, source: "SourceSnapshot", secrets: dict[str, str], *, no_cache: bool) -> str:
        env = {**self.env, **secrets, "DOCKER_BUILDKIT": "1"}
        args = ["build", "--platform", self.platform, "--file", "Dockerfile"]
        if no_cache:
            args.append("--no-cache")
        for proxy in _contained.PROXY_ARGS:
            args.extend(("--build-arg", proxy))
        for key in secrets:
            args.extend(("--secret", f"id={key},env={key}"))
        # Archive the captured bytes with their Linux modes, including those captured on Windows.
        with tempfile.TemporaryDirectory(prefix="legion-base-") as directory, tempfile.TemporaryFile() as context:
            root = Path(directory)
            iidfile = root / "image-id"
            with tarfile.open(fileobj=context, mode="w") as archive:
                for entry in source.entries:
                    item = tarfile.TarInfo(entry.path)
                    item.mode = entry.mode
                    if entry.data is None:
                        item.type = tarfile.DIRTYPE
                        archive.addfile(item)
                    else:
                        item.size = len(entry.data)
                        archive.addfile(item, io.BytesIO(entry.data))
            context.seek(0)
            result = self.run(*args, "--iidfile", str(iidfile), "-", timeout=_contained.BUILD_SECONDS, env=env, stdin=context, cwd=root)
            return _files.read_text(iidfile).strip() if result.exit_code == 0 else ""

    def resolve(self, reference: str) -> str:
        result = self.run("pull", "--platform", self.platform, reference, timeout=_contained.BUILD_SECONDS)
        image = self.inspect(reference) if result.exit_code == 0 else None
        if image is not None:
            digests = image.get("RepoDigests")
            digest = reference.split("@")[1]
            if isinstance(digests, list) and any(isinstance(item, str) and item.endswith(f"@{digest}") for item in digests):
                return str(image["Id"])
        return ""

    def check(self, image: str) -> tuple[str, ...]:
        script = (_contained.DEFINITION / "check.sh").read_bytes().replace(b"\r\n", b"\n")  # file-ok: Legion's own package
        args = ["run", "--rm", "--interactive", "--pull=never", "--platform", self.platform, "--network=none", "--cap-drop=ALL", "--security-opt=no-new-privileges"]
        for proxy in _contained.PROXY_ARGS:
            args.extend(("--env", proxy))
        with tempfile.TemporaryFile() as stream:
            stream.write(script)
            stream.seek(0)
            result = self.run(*args, "--entrypoint", "/bin/sh", image, "-s", "base", stdin=stream)
        if result.exit_code == 0:
            return ()
        if result.exit_code == 127 or ("/bin/sh" in result.error and "no such file or directory" in result.error):
            return ("POSIX shell",)
        missing = tuple(dict.fromkeys(result.output.strip().split(", ")))
        if result.exit_code == 1 and set(missing) <= _MISSING:
            return missing
        raise SecurityError("Docker did not complete the base check.")
