# The checks that must pass before a Contained member's container is started: tools, local Docker, image and closed profile.

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from legion.core._plugin import PLUGIN_ROOT
from legion.core._run import hidden_creation_flags
from legion.services.accounts._launchers import find_command
from legion.services.dispatch._security import SecurityError

DEFINITION = PLUGIN_ROOT / "containment"
# The Legion package itself; the image carries it beside the hooks that import it.
PACKAGE = Path(__file__).resolve().parents[2]
LOCAL_PIPE = "npipe:////./pipe/"
BUILD_SECONDS = 1800
CHECK_SECONDS = 60
# The only keys a Legion definition uses. The runner adds the keys that carry per-run paths and names them in `rendered`.
ALLOWED_KEYS = frozenset({"name", "image", "remoteUser", "containerUser", "updateRemoteUserUID", "overrideCommand", "runArgs"})
REQUIRED_RUN_ARGS = frozenset({"--cap-drop=ALL", "--security-opt=no-new-privileges"})
ALLOWED_RUN_ARGS = REQUIRED_RUN_ARGS
ROOT_USERS = ("", "root", "0")
PINNED_BASE = re.compile(r"^FROM\s+\S+@sha256:[0-9a-f]{64}(\s+AS\s+\S+)?\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class Container:
    docker: Path
    devcontainer: Path
    tag: str
    # The immutable ID of the image built and checked in this preflight; launch by this ID, not by the tag.
    image: str
    # The endpoint every later docker and devcontainer call must use, so none can reach another engine.
    endpoint: str


def profile_issues(config: object, rendered: frozenset[str] = frozenset()) -> list[str]:
    if not isinstance(config, dict):
        return ["the definition is not an object"]
    issues = [f"{key} is outside the closed profile" for key in config if key not in ALLOWED_KEYS | rendered]
    run_args = config.get("runArgs", [])
    if not isinstance(run_args, list) or any(argument not in ALLOWED_RUN_ARGS for argument in run_args):
        issues.append("runArgs is outside the closed profile")
    return issues


# The Legion definition must also carry the values that make the profile closed, not only avoid forbidden keys.
def required_issues(config: dict[str, object]) -> list[str]:
    issues = [f"{key} must name a non-root user" for key in ("remoteUser", "containerUser") if str(config.get(key) or "").split(":")[0] in ROOT_USERS]
    run_args = config.get("runArgs")
    if not isinstance(run_args, list) or not set(run_args) >= REQUIRED_RUN_ARGS:
        issues.append("runArgs must hold " + " and ".join(sorted(REQUIRED_RUN_ARGS)))
    return issues


def definition_issues(folder: Path) -> list[str]:
    try:
        config = json.loads((folder / "devcontainer.json").read_text(encoding="utf-8"))
        dockerfile = (folder / "Dockerfile").read_text(encoding="utf-8")
    except (OSError, ValueError) as error:
        return [f"the Legion container definition cannot be read: {error}"]
    issues = profile_issues(config)
    if not issues:
        issues = required_issues(config)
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


def _is_local(endpoint: str) -> bool:
    if endpoint.startswith("unix:///"):
        return True
    # Only the pipe of this machine: a pipe on another host is named by its host before the path.
    return endpoint.startswith(LOCAL_PIPE)


# The one endpoint docker would use. Two selections at once are refused instead of guessed.
def _local_endpoint(docker: Path) -> str:
    if os.environ.get("DOCKER_HOST") and os.environ.get("DOCKER_CONTEXT"):
        raise SecurityError("DOCKER_HOST and DOCKER_CONTEXT are both set; keep one so the Docker engine is unambiguous")
    endpoint = os.environ.get("DOCKER_HOST") or _run([str(docker), "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"], CHECK_SECONDS).stdout.strip()
    if not _is_local(endpoint):
        raise SecurityError("Contained members need a local Docker engine; the configured Docker endpoint is not local")
    return endpoint


def _inspect(docker: Path, endpoint: str, reference: str) -> dict[str, object] | None:
    result = _run([str(docker), "--host", endpoint, "image", "inspect", reference], CHECK_SECONDS)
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
    if str(config.get("User") or "root").split(":")[0] in ROOT_USERS:
        issues.append("the image does not run as a non-root user")
    if config.get("Volumes"):
        issues.append("the image declares volumes")
    if config.get("Entrypoint"):
        issues.append("the image sets an entrypoint")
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


# Refuses before any container exists. Every preflight builds from the packaged inputs (Docker's layer cache keeps a repeat quick)
# and checks the image by the immutable ID that build returns, so a stale or retagged local image is never trusted.
def preflight(definition: Path | None = None) -> Container:
    definition = DEFINITION if definition is None else definition
    if issues := definition_issues(definition):
        raise SecurityError("; ".join(issues))
    docker, devcontainer = _required("docker"), _required("devcontainer")
    endpoint = _local_endpoint(docker)
    if _run([str(devcontainer), "--version"], CHECK_SECONDS).returncode:
        raise SecurityError("the devcontainer command does not run")
    digest = hashlib.sha256()
    for path in (definition / "Dockerfile", definition / "devcontainer.json", PLUGIN_ROOT / "plugin.json"):
        digest.update(path.read_bytes())
    tag = f"legion-member:{digest.hexdigest()[:16]}"
    print("Preparing the Legion member image...", file=sys.stderr, flush=True)
    with tempfile.TemporaryDirectory() as scratch:
        id_file = Path(scratch) / "image-id"
        command = [str(docker), "--host", endpoint, "build", "--tag", tag, "--iidfile", str(id_file)]
        command += ["--build-context", f"plugin={PLUGIN_ROOT}", "--build-context", f"legion={PACKAGE}", "--file", str(definition / "Dockerfile"), str(definition)]
        built = _run(command, BUILD_SECONDS)
        image_id = id_file.read_text(encoding="utf-8").strip() if not built.returncode and id_file.is_file() else ""
    if not image_id:
        detail = " ".join(built.stderr.split())[-300:] or "the build returned no image ID"
        raise SecurityError(f"docker build of the Legion member image failed: {detail}")
    image = _inspect(docker, endpoint, image_id)
    if image is None or image.get("Id") != image_id:
        raise SecurityError("the built Legion member image cannot be inspected by its ID")
    if issues := _image_issues(image):
        raise SecurityError("; ".join(issues))
    return Container(docker, devcontainer, tag, image_id, endpoint)
