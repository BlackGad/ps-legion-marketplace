# The checks that must pass before a Contained member's container is started: tools, local Docker, image and closed profile.

import hashlib
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from legion.core._plugin import PLUGIN_ROOT
from legion.core._run import hidden_creation_flags
from legion.services.accounts._launchers import find_command
from legion.services.dispatch._security import SecurityError

DEFINITION = PLUGIN_ROOT / "containment"
LOCAL_ENDPOINTS = ("unix://", "npipe://")
BUILD_SECONDS = 1800
CHECK_SECONDS = 60
# The only keys a Legion definition uses. The runner adds the keys that carry per-run paths and names them in `rendered`.
ALLOWED_KEYS = frozenset({"name", "image", "remoteUser", "containerUser", "updateRemoteUserUID", "overrideCommand", "runArgs"})
ALLOWED_RUN_ARGS = frozenset({"--cap-drop=ALL", "--security-opt=no-new-privileges"})
PINNED_BASE = re.compile(r"^FROM\s+\S+@sha256:[0-9a-f]{64}(\s+AS\s+\S+)?\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class Container:
    docker: Path
    devcontainer: Path
    tag: str
    image: str


def profile_issues(config: object, rendered: frozenset[str] = frozenset()) -> list[str]:
    if not isinstance(config, dict):
        return ["the definition is not an object"]
    issues = [f"{key} is outside the closed profile" for key in config if key not in ALLOWED_KEYS | rendered]
    run_args = config.get("runArgs", [])
    if not isinstance(run_args, list) or any(argument not in ALLOWED_RUN_ARGS for argument in run_args):
        issues.append("runArgs is outside the closed profile")
    return issues


def definition_issues(folder: Path) -> list[str]:
    try:
        config = json.loads((folder / "devcontainer.json").read_text(encoding="utf-8"))
        dockerfile = (folder / "Dockerfile").read_text(encoding="utf-8")
    except (OSError, ValueError) as error:
        return [f"the Legion container definition cannot be read: {error}"]
    issues = profile_issues(config)
    bases = [line.strip() for line in dockerfile.splitlines() if line.strip().upper().startswith("FROM ")]
    if not bases or not all(PINNED_BASE.match(line) for line in bases):
        issues.append("the base image is not pinned by digest")
    return issues


def _run(command: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=hidden_creation_flags(),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise SecurityError(f"{Path(command[0]).stem} {command[1]} did not finish: {error}") from None


def _require_local_endpoint(docker: Path) -> None:
    endpoint = os.environ.get("DOCKER_HOST") or _run([str(docker), "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"], CHECK_SECONDS).stdout.strip()
    if not endpoint.startswith(LOCAL_ENDPOINTS):
        raise SecurityError("Contained members need a local Docker engine; the configured Docker endpoint is not local")


def _inspect(docker: Path, tag: str) -> dict[str, object] | None:
    result = _run([str(docker), "image", "inspect", tag], CHECK_SECONDS)
    if result.returncode:
        return None
    try:
        (image,) = json.loads(result.stdout)
    except ValueError:
        raise SecurityError("docker returned an unreadable image description") from None
    return image


def _image_issues(image: dict[str, object]) -> list[str]:
    config = image.get("Config")
    if not isinstance(config, dict):
        return ["the image has no configuration"]
    issues = []
    if str(config.get("User") or "root").split(":")[0] in ("root", "0"):
        issues.append("the image does not run as a non-root user")
    if config.get("Volumes"):
        issues.append("the image declares volumes")
    labels = config.get("Labels") or {}
    try:
        metadata = json.loads(labels.get("devcontainer.metadata", "[]"))
    except ValueError:
        return [*issues, "the image metadata is not readable"]
    for entry in metadata if isinstance(metadata, list) else [metadata]:
        issues.extend(profile_issues(entry))
    return issues


def _required(name: str) -> Path:
    found = find_command(name)
    if found is None:
        raise SecurityError(f"Contained members need {name} on PATH; ask the owner to install it")
    return found


# Refuses before any container exists. The image is built locally on first use and found again by the hash of its definition.
def preflight(definition: Path = DEFINITION) -> Container:
    if issues := definition_issues(definition):
        raise SecurityError("; ".join(issues))
    docker, devcontainer = _required("docker"), _required("devcontainer")
    _require_local_endpoint(docker)
    if _run([str(devcontainer), "--version"], CHECK_SECONDS).returncode:
        raise SecurityError("the devcontainer command does not run")
    digest = hashlib.sha256()
    for path in (definition / "Dockerfile", definition / "devcontainer.json", PLUGIN_ROOT / "plugin.json"):
        digest.update(path.read_bytes())
    tag = f"legion-member:{digest.hexdigest()[:16]}"
    image = _inspect(docker, tag)
    if image is None:
        print("Building the Legion member image (first use only)...", file=sys.stderr, flush=True)
        built = _run([str(docker), "build", "--tag", tag, "--build-context", f"plugin={PLUGIN_ROOT}", "--file", str(definition / "Dockerfile"), str(definition)], BUILD_SECONDS)
        image = _inspect(docker, tag) if not built.returncode else None
        if image is None:
            detail = " ".join(built.stderr.split())[-300:] or "the image is missing after the build"
            raise SecurityError(f"docker build of the Legion member image failed: {detail}")
    if issues := _image_issues(image):
        raise SecurityError("; ".join(issues))
    return Container(docker, devcontainer, tag, str(image["Id"]))
