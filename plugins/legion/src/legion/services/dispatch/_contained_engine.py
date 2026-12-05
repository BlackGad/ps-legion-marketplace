# Check and remove only the container that carries a host-generated dispatch label.

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

from filelock import FileLock

from legion.core import _home
from legion.services.dispatch import _contained
from legion.services.dispatch._security import SecurityError

GUEST_REPO = "/work/repo"
GUEST_OUT = "/work/out"
GUEST_REPORT = f"{GUEST_OUT}/report.md"
GUEST_BRIEF = "/work/in/brief.md"
GUEST_ACCOUNT = "/member/account"
GUEST_USER = "member"
GUEST_TOOLS = {"claude": "/usr/local/bin/claude", "codex": "/usr/local/bin/codex"}
OWNER_LABEL = "org.legion.dispatch"
UP_RESULT = "up.json"
CONTAINER_ID = re.compile(r"[0-9a-f]{64}")


class RecordedLaunch(TypedDict):
    container_owner: str
    docker: str
    devcontainer: str
    endpoint: str
    engine: str
    image: str
    commit: str
    ref: str | None
    launch_id: str


@dataclass(frozen=True)
class Mount:
    source: Path
    target: str
    writable: bool

    def argument(self) -> str:
        source = str(self.source)
        if any(char in source for char in ',"$\r\n'):
            raise SecurityError("a Contained bind source has characters the Docker mount syntax cannot safely pass")
        mode = "" if self.writable else ",readonly"
        return f"type=bind,source={source},target={self.target}{mode}"

    def matches(self, actual: dict[str, object]) -> bool:
        source = actual.get("Source")
        return (
            actual.get("Type") == "bind"
            and actual.get("Destination") == self.target
            and actual.get("RW") is self.writable
            and actual.get("Propagation") == "rprivate"
            and isinstance(source, str)
            and Path(source).is_absolute()
            and _home.same_path(_home.resolve_directory(Path(source)), _home.resolve_directory(self.source))
        )


@dataclass(frozen=True)
class Owner:
    token: str
    docker: Path
    endpoint: str
    engine: str

    @classmethod
    def from_launch(cls, launch: RecordedLaunch) -> "Owner":
        token = launch.get("container_owner", "")
        if not re.fullmatch(r"[0-9a-f]{32}", token) or not _contained.local_endpoint(launch.get("endpoint", "")):
            raise SecurityError("the recorded Contained container owner is invalid")
        return cls(token, Path(launch["docker"]), launch["endpoint"], launch["engine"])

    def lock(self, home: Path, *, timeout: float = 0) -> FileLock:
        path = _home.run_folder(home) / f"contained-{self.token}.lock"
        if not _home.owner_path_safe(path, home):
            raise SecurityError(_home.link_refusal(path))
        return FileLock(path, timeout=timeout)

    @property
    def label(self) -> str:
        return f"{OWNER_LABEL}={self.token}"

    def environment(self) -> dict[str, str]:
        return _contained.docker_environment(self.endpoint)

    def require_engine(self) -> None:
        if _contained.engine_id(self.docker, self.environment()) != self.engine:
            raise SecurityError("the recorded Contained Docker engine has changed")

    def docker_command(self, *args: str) -> list[str]:
        # The endpoint is carried in the environment for both Docker and the Dev Container CLI.
        return [str(self.docker), *args]

    def remove(self) -> None:
        self.require_engine()
        for id in self._list():
            _contained.run(self.docker_command("rm", "--force", id), env=self.environment())
        if self._list():
            raise SecurityError("Docker has not confirmed removal of the Contained container")

    def _list(self) -> list[str]:
        listed = _contained.run(self.docker_command("ps", "--all", "--no-trunc", "--filter", f"label={self.label}", "--format", "{{.ID}}"), env=self.environment())
        ids = listed.output.split()
        if listed.exit_code or any(not CONTAINER_ID.fullmatch(id) for id in ids):
            raise SecurityError("Docker could not list the owned Contained containers")
        return ids


def _closed_profile(host: dict[str, object], ports: dict[str, object]) -> bool:
    forbidden = ("Privileged", "CapAdd", "Devices", "DeviceRequests", "DeviceCgroupRules", "PortBindings", "PublishAllPorts", "VolumesFrom", "Tmpfs", "GroupAdd", "Links")
    return (
        not any(host.get(name) for name in forbidden)
        and host.get("CapDrop") == ["ALL"]
        and host.get("SecurityOpt") in (["no-new-privileges"], ["no-new-privileges:true"])
        and host.get("NetworkMode") in ("default", "bridge")
        and host.get("PidMode") in ("", "private")
        and host.get("IpcMode") in ("", "private")
        and host.get("UTSMode") in ("", "private")
        and host.get("UsernsMode") in ("", "private")
        and host.get("CgroupnsMode") in ("", "private")
        and not any(ports.values())
    )


def verify(owner: Owner, id: str, image: str, mounts: tuple[Mount, ...]) -> None:
    owner.require_engine()
    checked = _contained.run(owner.docker_command("inspect", "--type", "container", id), env=owner.environment())
    if checked.exit_code:
        raise SecurityError("Docker could not inspect the Contained container")
    try:
        (container,) = json.loads(checked.output)
        config, host = container["Config"], container["HostConfig"]
        actual = container["Mounts"]
        ports = container["NetworkSettings"]["Ports"] or {}
        running = container["State"]["Running"] is True
        matches = (
            container["Id"] == id
            and (config["Labels"] or {}).get(OWNER_LABEL) == owner.token
            and container["Image"] == image
            and config["User"] == GUEST_USER
            and running
            and _closed_profile(host, ports)
            and len(actual) == len(mounts)
            and all(any(mount.matches(entry) for entry in actual) for mount in mounts)
        )
    except (AttributeError, KeyError, OSError, TypeError, ValueError):
        matches = False
    if not matches:
        raise SecurityError("the Contained container failed inspection of its identity, mounts or closed profile")
