# The checks that must pass before a Contained member's container is started: tools, local Docker, image and closed profile.

import hashlib
import json
import os
import re
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from legion.core._plugin import PLUGIN_ROOT
from legion.core._run import RunResult, run_command
from legion.services.accounts._launchers import find_command
from legion.services.dispatch._security import SecurityError

DEFINITION = PLUGIN_ROOT / "containment"
# The Legion package itself; the image carries it beside the hooks that import it.
PACKAGE = Path(__file__).resolve().parents[2]
BUILD_SECONDS = 1800
CHECK_SECONDS = 60
GUEST_USER = "member"
# The only keys a Legion definition uses. The runner adds the keys that carry per-run paths and names them in `rendered`.
ALLOWED_KEYS = frozenset({"name", "image", "remoteUser", "containerUser", "updateRemoteUserUID", "overrideCommand", "runArgs"})
RUN_ARGS = frozenset({"--cap-drop=ALL", "--security-opt=no-new-privileges"})
ROOT_USERS = ("", "root", "0")
PINNED_BASE = re.compile(r"^FROM\s+\S+@sha256:[0-9a-f]{64}(\s+AS\s+\S+)?\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class Container:
    docker: Path
    devcontainer: Path
    tag: str
    # The immutable ID of the image built and checked in this preflight; launch by this ID, not by the tag.
    image: str
    endpoint: str
    engine: str


def profile_issues(config: object, rendered: frozenset[str] = frozenset()) -> list[str]:
    if not isinstance(config, dict):
        return ["the definition is not an object"]
    issues = [f"{key} is outside the closed profile" for key in config if key not in ALLOWED_KEYS | rendered]
    run_args = config.get("runArgs", [])
    if not isinstance(run_args, list) or any(not isinstance(argument, str) or argument not in RUN_ARGS for argument in run_args):
        issues.append("runArgs is outside the closed profile")
    return issues


# The Legion definition must also carry the values that make the profile closed, not only avoid forbidden keys.
def definition_profile_issues(config: object) -> list[str]:
    issues = profile_issues(config)
    if issues or not isinstance(config, dict):
        return issues
    issues = [f"{key} must name a non-root user ({GUEST_USER})" for key in ("remoteUser", "containerUser") if config.get(key) != GUEST_USER]
    if set(config.get("runArgs", [])) != RUN_ARGS:
        issues.append("runArgs must hold " + " and ".join(sorted(RUN_ARGS)))
    if config.get("updateRemoteUserUID") is not False:
        issues.append("updateRemoteUserUID must be false")
    if config.get("overrideCommand") is not True:
        issues.append("overrideCommand must be true")
    return issues


def definition_issues(folder: Path) -> list[str]:
    try:
        config = json.loads((folder / "devcontainer.json").read_text(encoding="utf-8"))
        dockerfile = (folder / "Dockerfile").read_text(encoding="utf-8")
    except (OSError, ValueError) as error:
        return [f"the Legion container definition cannot be read: {error}"]
    issues = definition_profile_issues(config)
    bases = [line.strip() for line in dockerfile.splitlines() if line.strip().upper().startswith("FROM ")]
    if not bases or not all(PINNED_BASE.match(line) for line in bases):
        issues.append("the base image is not pinned by digest")
    return issues


def run(command: list[str], timeout: int = CHECK_SECONDS, *, env: dict[str, str] | None = None, cwd: Path | None = None) -> RunResult:
    try:
        result = run_command(command[0], command[1:], timeout, env, cwd)
    except OSError as error:
        raise SecurityError(f"{Path(command[0]).stem} {command[1]} did not finish: {error}") from None
    if result.timed_out:
        raise SecurityError(f"{Path(command[0]).stem} {command[1]} timed out")
    return result


def _local_endpoint(docker: Path) -> str:
    endpoint = os.environ.get("DOCKER_HOST")
    if endpoint and os.environ.get("DOCKER_CONTEXT"):
        raise SecurityError("DOCKER_HOST and DOCKER_CONTEXT are both set; keep one so the Docker engine is unambiguous")
    if not endpoint:
        result = run([str(docker), "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"])
        endpoint = result.output.strip() if result.exit_code == 0 else ""
    if not local_endpoint(endpoint):
        raise SecurityError("Contained members need a local Docker engine; the configured Docker endpoint is not local")
    return endpoint


def local_endpoint(endpoint: str) -> bool:
    return endpoint.startswith(("unix:///", "npipe:////./pipe/")) and not any(char.isspace() for char in endpoint)


def docker_environment(endpoint: str) -> dict[str, str]:
    env = os.environ.copy()
    env.pop("DOCKER_CONTEXT", None)
    env.pop("BUILDX_BUILDER", None)
    env.pop("BUILDKIT_HOST", None)
    env["DOCKER_HOST"] = endpoint
    return env


def docker_command(docker: Path, endpoint: str, *args: str) -> list[str]:
    return [str(docker), "--host", endpoint, *args]


def engine_id(docker: Path, endpoint: str) -> str:
    result = run(docker_command(docker, endpoint, "info", "--format", "{{.ID}}"), env=docker_environment(endpoint))
    if result.exit_code or not result.output.strip():
        raise SecurityError("the Contained Docker engine is unavailable")
    return result.output.strip()


def _inspect(docker: Path, endpoint: str, image_id: str, env: dict[str, str]) -> dict[str, object] | None:
    result = run(docker_command(docker, endpoint, "image", "inspect", image_id), env=env)
    if result.exit_code:
        return None
    try:
        (image,) = json.loads(result.output)
    except ValueError:
        raise SecurityError("docker returned an unreadable image description") from None
    return image if isinstance(image, dict) else None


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


def _definition_tag(definition: Path) -> str:
    digest = hashlib.sha256()
    for folder in (definition, PLUGIN_ROOT / "skills", PLUGIN_ROOT / "hooks", PACKAGE):
        for path in sorted(folder.rglob("*")):
            relative = path.relative_to(folder)
            if path.is_file() and "__pycache__" not in relative.parts:
                digest.update(relative.as_posix().encode("utf-8") + b"\0")
                digest.update(hashlib.sha256(path.read_bytes()).digest())
    digest.update((PLUGIN_ROOT / "plugin.json").read_bytes())
    return f"legion-member:{digest.hexdigest()[:16]}"


# A warm run can reuse the previously built image while the definition and local tag still name it.
def preflight(definition: Path | None = None, *, previous: tuple[str, str] | None = None) -> Container:
    definition = DEFINITION if definition is None else definition
    if issues := definition_issues(definition):
        raise SecurityError("; ".join(issues))
    docker, devcontainer = _required("docker"), _required("devcontainer")
    endpoint = _local_endpoint(docker)
    env = docker_environment(endpoint)
    engine = engine_id(docker, endpoint)
    tag = _definition_tag(definition)
    if previous and previous[0] == tag:
        cached = _inspect(docker, endpoint, tag, env)
        if cached and cached.get("Id") == previous[1]:
            return Container(docker, devcontainer, tag, previous[1], endpoint, engine)
    if run([str(devcontainer), "--version"], env=env).exit_code:
        raise SecurityError("the devcontainer command does not run")
    print("Preparing the Legion member image...", file=sys.stderr, flush=True)
    with tempfile.TemporaryDirectory() as scratch:
        id_file = Path(scratch) / "image-id"
        command = docker_command(docker, endpoint, "build", "--tag", tag, "--iidfile", str(id_file))
        command += ["--build-context", f"plugin={PLUGIN_ROOT}", "--build-context", f"legion={PACKAGE}", "--file", str(definition / "Dockerfile"), str(definition)]
        built = run(command, BUILD_SECONDS, env=env)
        image_id = id_file.read_text(encoding="utf-8").strip() if not built.exit_code and id_file.is_file() else ""
    if not image_id:
        detail = " ".join(built.error.split())[-300:] or "the build returned no image ID"
        raise SecurityError(f"docker build of the Legion member image failed: {detail}")
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image_id):
        raise SecurityError("the Docker image ID is not a full digest")
    image = _inspect(docker, endpoint, image_id, env)
    if image is None or image.get("Id") != image_id:
        raise SecurityError("the built Legion member image cannot be inspected by its ID")
    if issues := _image_issues(image):
        raise SecurityError("; ".join(issues))
    return Container(docker, devcontainer, tag, image_id, endpoint, engine)
