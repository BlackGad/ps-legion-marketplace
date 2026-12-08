# The checks that must pass before a Contained member's container is started: tools, local Docker, image and closed profile.

import hashlib
import json
import os
import re
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import IO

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
RUN_ARGS = frozenset({"--cap-drop=ALL", "--security-opt=no-new-privileges", "--runtime=runc"})
IMAGE_ID = re.compile(r"sha256:[0-9a-f]{64}")
# A build must not see the owner's proxy settings, which can carry credentials.
PROXY_ARGS = [f"{name}=" for word in ("HTTP", "HTTPS", "FTP", "NO", "ALL") for name in (f"{word}_PROXY", f"{word.lower()}_proxy")]
# A recipe is a digest-pinned FROM line and an optional POSIX shell script, for the stock toolchain and a repository alike.
RECIPE = "Dockerfile.legion"
_NAME = r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*"
_REGISTRY = r"(?:[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*|\[[0-9A-Fa-f:]+\])(?::[0-9]+)?"
_TAG = r":[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}"
_FROM = re.compile(rf"FROM ((?:{_REGISTRY}/)?(?:{_NAME}/)*{_NAME}(?:{_TAG})?@sha256:[0-9a-f]{{64}})")
# Control characters other than tab, CR and LF, and the characters that reorder text, can hide recipe lines.
_HIDING = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")


@dataclass(frozen=True)
class ToolchainRecipe:
    blob: bytes
    base_image: str
    script: str

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.blob).hexdigest()


def parse_recipe(blob: bytes) -> ToolchainRecipe:
    try:
        text = blob.decode("utf-8").replace("\r\n", "\n")
    except UnicodeDecodeError:
        raise SecurityError(f"Save {RECIPE} as UTF-8.") from None
    if "\r" in text:
        raise SecurityError(f"Use LF or CRLF text in {RECIPE}.")
    if _HIDING.search(text):
        raise SecurityError(f"Remove control and text direction characters from {RECIPE}.")
    first, _, script = text.partition("\n")
    match = _FROM.fullmatch(first)
    if match is None:
        raise SecurityError(f"Start {RECIPE} with FROM <image>@sha256:<64 lowercase hex digits>.")
    return ToolchainRecipe(blob, match[1], script)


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
        stock = (folder / RECIPE).read_bytes()
    except (OSError, ValueError) as error:
        return [f"the Legion container definition cannot be read: {error}"]
    issues = definition_profile_issues(config)
    try:
        parse_recipe(stock)
    except SecurityError as error:
        issues.append(f"the stock toolchain is not a digest-pinned recipe: {error}")
    return issues


def run(command: list[str], timeout: int = CHECK_SECONDS, *, env: dict[str, str] | None = None, cwd: Path | None = None, stdin: IO[bytes] | None = None) -> RunResult:
    try:
        result = run_command(command[0], command[1:], timeout, env, cwd) if stdin is None else run_command(command[0], command[1:], timeout, env, cwd, stdin=stdin)
    except OSError as error:
        raise SecurityError(f"{Path(command[0]).stem} {command[1]} did not finish: {error}") from None
    if result.timed_out:
        raise SecurityError(f"{Path(command[0]).stem} {command[1]} timed out")
    return result


def selected_local_endpoint(docker: Path, *, env: dict[str, str] | None = None) -> str:
    settings = os.environ if env is None else env
    endpoint = settings.get("DOCKER_HOST")
    if endpoint and settings.get("DOCKER_CONTEXT"):
        raise SecurityError("DOCKER_HOST and DOCKER_CONTEXT are both set; keep one so the Docker engine is unambiguous")
    if not endpoint:
        result = run([str(docker), "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"], env=env)
        if result.exit_code or not result.output.strip():
            raise SecurityError("Docker could not resolve the selected context; select a working local context or set DOCKER_HOST to its local socket")
        endpoint = result.output.strip()
    if not local_endpoint(endpoint):
        raise SecurityError("Contained members need a local Docker engine; select a local Docker context or set DOCKER_HOST to its local socket")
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


def engine_id(docker: Path, endpoint: str, *, env: dict[str, str] | None = None) -> str:
    result = run(docker_command(docker, endpoint, "info", "--format", "{{.ID}}"), env=docker_environment(endpoint) if env is None else env)
    if result.exit_code or not result.output.strip():
        raise SecurityError("the Contained Docker engine is unavailable; start Docker and make sure this login can access its socket")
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
    if config.get("User") != GUEST_USER:
        issues.append("the image must run as the non-root user member")
    if config.get("WorkingDir") != "/work":
        issues.append("the image has an unexpected working directory")
    if config.get("Volumes"):
        issues.append("the image declares volumes")
    if config.get("Entrypoint"):
        issues.append("the image sets an entrypoint")
    health = config.get("Healthcheck")
    if health and (not isinstance(health, dict) or health.get("Test") != ["NONE"]):
        issues.append("the image sets a health check")
    labels = config.get("Labels") or {}
    try:
        metadata = json.loads(labels.get("devcontainer.metadata", "[]")) if isinstance(labels, dict) else None
    except (TypeError, ValueError):
        return [*issues, "the image metadata is not readable"]
    if metadata != [{"remoteUser": GUEST_USER}]:
        entries = metadata if isinstance(metadata, list) else [metadata]
        issues.extend(issue for entry in entries for issue in profile_issues(entry))
        issues.append("the image has unexpected Dev Container metadata")
    return issues


def _required(name: str) -> Path:
    found = find_command(name)
    if found is None:
        raise SecurityError(f"Contained members need {name} on PATH; ask the owner to install it")
    return found


def check_devcontainer(program: Path) -> None:
    if run([str(program), "--version"]).exit_code:
        raise SecurityError("the devcontainer command does not run; repair it and verify devcontainer --version")


def _image_inputs(definition: Path, recipe: ToolchainRecipe | None) -> tuple[str, dict[str, bytes]]:
    files = {name: (definition / name).read_bytes() for name in (RECIPE, "devcontainer.json", "guest.py", "check.sh")}
    files["Dockerfile"] = (definition / "Dockerfile.stock").read_bytes()
    files["plugin.json"] = (PLUGIN_ROOT / "plugin.json").read_bytes()
    for name, folder in (("skills", PLUGIN_ROOT / "skills"), ("hooks", PLUGIN_ROOT / "hooks"), ("legion", PACKAGE)):
        for path in sorted(folder.rglob("*")):
            relative = path.relative_to(folder)
            if path.is_file() and "__pycache__" not in relative.parts and relative.parts[0] != "_plugin_data":
                files[f"{name}/{relative.as_posix()}"] = path.read_bytes()
    digest = hashlib.sha256((recipe.digest if recipe else "stock").encode("ascii") + b"\0")
    for name, data in sorted(files.items()):
        digest.update(name.encode("utf-8") + b"\0")
        digest.update(hashlib.sha256(data).digest())
    # The stock toolchain has the same recipe format and build step as a repository's recipe.
    stock = files.pop(RECIPE)
    recipe = recipe or parse_recipe(stock)
    del files["devcontainer.json"]
    files["check.sh"] = files["check.sh"].replace(b"\r\n", b"\n")
    script = ""
    if recipe.script:
        files["toolchain.sh"] = recipe.script.encode("utf-8")
        script = "COPY toolchain.sh /opt/legion/toolchain.sh\nRUN /bin/sh -e /opt/legion/toolchain.sh\n"
    setup = 'USER root\nWORKDIR /\nSHELL ["/bin/sh", "-c"]\nENV HOME=/root PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin\n'
    files["Dockerfile"] = f"FROM {recipe.base_image}\n{setup}{script}".encode() + files["Dockerfile"]
    return f"legion-member:{digest.hexdigest()}", files


def _build(docker: Path, endpoint: str, tag: str, env: dict[str, str], files: dict[str, bytes], *, report_build_output: bool) -> str:
    print("Preparing the Legion member image...", file=sys.stderr, flush=True)
    with tempfile.TemporaryDirectory() as scratch:
        root = Path(scratch)
        context = root / "context"
        for name, data in files.items():
            path = context / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        id_file = root / "image-id"
        build_args = [word for argument in PROXY_ARGS for word in ("--build-arg", argument)]
        command = docker_command(docker, endpoint, "build", "--tag", tag, "--iidfile", str(id_file), "--file", str(context / "Dockerfile"), *build_args, str(context))
        built = run(command, BUILD_SECONDS, env={**env, "BUILDKIT_PROGRESS": "plain"}, cwd=root)
        image_id = id_file.read_text(encoding="utf-8").strip() if not built.exit_code and id_file.is_file() else ""
    if not image_id:
        if not report_build_output:
            raise SecurityError("Docker could not build the stock Legion member image; check the local Docker engine and its network access")
        # Build output comes from the recipe and the base image, so it goes to the log, not into the refusal.
        print((built.output + "\n" + built.error)[-4000:], file=sys.stderr, flush=True)
        raise SecurityError("docker build of the Legion member image failed; see the Legion log and check Dockerfile.legion")
    if not IMAGE_ID.fullmatch(image_id):
        raise SecurityError("the Docker image ID is not a full digest")
    return image_id


# The journal can authorize image reuse after the previous container is gone.
def preflight(
    definition: Path | None = None,
    *,
    recipe: ToolchainRecipe | None = None,
    previous: Callable[[str, str, str], str | None] | None = None,
    report_build_output: bool = True,
) -> Container:
    definition = DEFINITION if definition is None else definition
    if issues := definition_issues(definition):
        raise SecurityError("; ".join(issues))
    docker, devcontainer = _required("docker"), _required("devcontainer")
    endpoint = selected_local_endpoint(docker)
    env = docker_environment(endpoint)
    engine = engine_id(docker, endpoint)
    tag, files = _image_inputs(definition, recipe)
    recorded = previous(tag, endpoint, engine) if previous is not None else None
    cached = _inspect(docker, endpoint, tag, env) if recorded and IMAGE_ID.fullmatch(recorded) else None
    image_id = recorded if cached and cached.get("Id") == recorded else None
    if image_id is None:
        check_devcontainer(devcontainer)
        image_id = _build(docker, endpoint, tag, env, files, report_build_output=report_build_output)
    image = _inspect(docker, endpoint, image_id, env)
    if image is None or image.get("Id") != image_id:
        raise SecurityError("the Legion member image cannot be inspected by its ID")
    if issues := _image_issues(image):
        raise SecurityError("; ".join(issues))
    return Container(docker, devcontainer, tag, image_id, endpoint, engine)
