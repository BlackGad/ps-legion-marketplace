# The checks that must pass before a Contained member's container is started: tools, local Docker, image and closed profile.

import hashlib
import io
import json
import os
import re
import sys
import tarfile
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from filelock import FileLock, Timeout

from legion.core import _home
from legion.core._plugin import PLUGIN_ROOT
from legion.core._run import RunResult, run_command
from legion.services.accounts._launchers import find_command
from legion.services.dispatch import _container_base, container_environments
from legion.services.dispatch._security import SecurityError
from legion.services.dispatch._tool_version import _OUTPUT, _VERSION, host_tool_version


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
TOOLS = {"claude": "Claude", "codex": "Codex"}
_LABEL = "io.legion.container."
_BUILD_CONTRACT = "legion-container-v1"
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
        base = (folder / "Dockerfile.base").read_text(encoding="utf-8")
    except (OSError, ValueError) as error:
        return [f"the Legion container definition cannot be read: {error}"]
    issues = definition_profile_issues(config)
    first = next((line for line in base.splitlines() if line and not line.startswith("#")), "")
    if not _FROM.fullmatch(first):
        issues.append("the packaged base must start from a digest-pinned image")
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


def engine_id(docker: Path, endpoint: str) -> str:
    result = run(docker_command(docker, endpoint, "info", "--format", "{{.ID}}"), env=docker_environment(endpoint))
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


def _fingerprint(*fields: str | bytes) -> str:
    digest = hashlib.sha256()
    for field in fields:
        data = field.encode("utf-8") if isinstance(field, str) else field
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    return f"sha256:{digest.hexdigest()}"


def tool_dockerfile(tool: str) -> Path:
    return PLUGIN_ROOT / "skills" / f"legion-{tool}" / "Dockerfile"


def _fixed_files(definition: Path) -> dict[str, bytes]:
    files = {name: (definition / name).read_bytes() for name in ("Dockerfile", "guest.py", "check.sh")}
    files["check.sh"] = files["check.sh"].replace(b"\r\n", b"\n")
    files["plugin.json"] = (PLUGIN_ROOT / "plugin.json").read_bytes()
    for name, folder in (("skills", PLUGIN_ROOT / "skills"), ("hooks", PLUGIN_ROOT / "hooks"), ("legion", PACKAGE)):
        for path in folder.rglob("*"):
            relative = path.relative_to(folder)
            excluded = {"__pycache__", "_plugin_data"} & set(relative.parts)
            if not excluded and path.is_file() and path.suffix not in {".pyc", ".pyo"}:
                files[f"{name}/{relative.as_posix()}"] = path.read_bytes()
    return files


def _inputs_digest(files: dict[str, bytes]) -> str:
    # Packaged files use one fixed tar mode across platforms.
    return _fingerprint(_BUILD_CONTRACT, *(field for name, data in sorted(files.items()) for field in (name, data)))


def _base_files(definition: Path, recipe: ToolchainRecipe | None = None) -> dict[str, bytes]:
    if recipe is None:
        return {"Dockerfile": (definition / "Dockerfile.base").read_bytes()}
    dockerfile = f'FROM {recipe.base_image}\nUSER root\nWORKDIR /\nSHELL ["/bin/sh", "-c"]\n'
    if not recipe.script:
        return {"Dockerfile": dockerfile.encode("utf-8")}
    dockerfile += "COPY toolchain.sh /tmp/toolchain.sh\nRUN /bin/sh -e /tmp/toolchain.sh && rm /tmp/toolchain.sh\n"
    return {"Dockerfile": dockerfile.encode("utf-8"), "toolchain.sh": recipe.script.encode("utf-8")}


def base_definition_hash(definition: Path) -> str:
    return _inputs_digest(_base_files(definition))


def _labels(image: dict[str, object]) -> dict[str, str]:
    config = image.get("Config")
    labels = config.get("Labels") if isinstance(config, dict) else None
    return {key.removeprefix(_LABEL): value for key, value in labels.items() if key.startswith(_LABEL) and isinstance(value, str)} if isinstance(labels, dict) else {}


def _image_ids(engine: _container_base.BaseEngine, labels: dict[str, str]) -> list[str]:
    filters = [arg for key, value in labels.items() for arg in ("--filter", f"label={_LABEL}{key}={value}")]
    listed = engine._run("image", "ls", "--all", "--no-trunc", "--format", "{{.ID}}", *filters)
    ids = listed.output.split()
    if listed.exit_code or any(not IMAGE_ID.fullmatch(id) for id in ids):
        raise SecurityError("Docker could not list Legion images.")
    return list(dict.fromkeys(ids))


def _images(engine: _container_base.BaseEngine, labels: dict[str, str]) -> list[dict[str, object]]:
    ids = _image_ids(engine, labels)
    if not ids:
        return []
    inspected = engine._run("image", "inspect", *ids)
    if inspected.exit_code:
        # A candidate can disappear between listing and inspection.
        images = [image for id in ids if (image := engine.inspect(id)) is not None]
    else:
        try:
            images = json.loads(inspected.output)
            if not isinstance(images, list) or any(not isinstance(image, dict) for image in images):
                raise ValueError
        except ValueError:
            raise SecurityError("Docker returned an unreadable image description.") from None
    return [
        image for image in images if image.get("Id") in ids and image.get("Os") == "linux" and image.get("Architecture") == engine.platform.split("/")[1] and labels.items() <= _labels(image).items()
    ]


def _base_labels(owner: str, engine: _container_base.BaseEngine, digest: str) -> dict[str, str]:
    return {"kind": "base", "owner": owner, "platform": engine.platform, "definition": digest}


def known_default_base(home: Path, engine: _container_base.BaseEngine, digest: str) -> str | None:

    images = _images(engine, _base_labels(container_environments.repository_key(home), engine, digest))
    return str(images[0]["Id"]) if images else None


@dataclass(frozen=True)
class _Selection:
    tool: str
    version: str | None
    base_id: str | None
    filters: dict[str, str]
    family: str

    def labels(self, base_id: str, version: str) -> dict[str, str]:
        return {
            **self.filters,
            "family": self.family,
            "base-id": base_id,
            "version": version,
            "fingerprint": _fingerprint(self.filters["selection"], base_id, version),
        }


def _selection(owner: str, engine: _container_base.BaseEngine, tool: str, fixed: dict[str, bytes], installer: bytes, base: str, base_id: str | None, lineage: str) -> _Selection:
    version = host_tool_version(tool)
    packaged = _inputs_digest({**fixed, "tool/Dockerfile": installer})
    selection = _fingerprint(engine.platform, tool, packaged, base, version or "")
    family = _fingerprint(engine.platform, tool, lineage)
    return _Selection(tool, version, base_id, {"owner": owner, "kind": "final", "tool": tool, "platform": engine.platform, "selection": selection}, family)


def _valid_final(labels: dict[str, str]) -> bool:
    selection, base_id, version = (labels.get(key, "") for key in ("selection", "base-id", "version"))
    return bool(len(version) <= 512 and IMAGE_ID.fullmatch(selection) and IMAGE_ID.fullmatch(base_id) and re.fullmatch(_VERSION, version)) and labels.get("fingerprint") == _fingerprint(
        selection, base_id, version
    )


def _current_image(engine: _container_base.BaseEngine, selected: _Selection) -> dict[str, object] | None:
    for image in _images(engine, selected.filters):
        labels = _labels(image)
        if (
            _valid_final(labels)
            and labels.get("family") == selected.family
            and (selected.base_id is None or labels["base-id"] == selected.base_id)
            and (selected.version is None or labels["version"] == selected.version)
            and not _image_issues(image)
        ):
            return image
    return None


def _fixed_inputs(definition: Path) -> dict[str, bytes]:
    return {**_fixed_files(definition), "devcontainer.json": (definition / "devcontainer.json").read_bytes()}


def current_image_id(home: Path, engine: _container_base.BaseEngine, tool: str, base: str, *, base_id: str | None, record: container_environments.LockRecord | None) -> str | None:

    selected = _selection(container_environments.repository_key(home), engine, tool, _fixed_inputs(DEFINITION), tool_dockerfile(tool).read_bytes(), base, base_id, base_id or "default")
    image = _current_image(engine, selected)
    if image is None:
        return None
    container_environments.check_final_env(image, record, lambda _: None)
    return str(image["Id"])


def _build(engine: _container_base.BaseEngine, files: dict[str, bytes], options: list[str], failure: str) -> str:
    # The local image-store builder resolves the checked handoff tag locally with pulling disabled.
    with tempfile.TemporaryDirectory(prefix="legion-layer-") as scratch, tempfile.TemporaryFile() as context:
        root = Path(scratch)
        iidfile = root / "image-id"
        with tarfile.open(fileobj=context, mode="w") as archive:
            for name, data in sorted(files.items()):
                entry = tarfile.TarInfo(name)
                entry.size = len(data)
                entry.mode = 0o644
                archive.addfile(entry, io.BytesIO(data))
        context.seek(0)
        proxies = [arg for proxy in PROXY_ARGS for arg in ("--build-arg", proxy)]
        try:
            result = engine._run(
                "build",
                "--pull=false",
                "--platform",
                engine.platform,
                "--iidfile",
                str(iidfile),
                "--file",
                "Dockerfile",
                *proxies,
                *options,
                "-",
                timeout=BUILD_SECONDS,
                env={**engine.env, "DOCKER_BUILDKIT": "0"},
                cwd=root,
                stdin=context,
            )
            image_id = iidfile.read_text(encoding="ascii").strip() if result.exit_code == 0 else ""
        except (OSError, ValueError, SecurityError):
            raise SecurityError(failure) from None
    image = engine.inspect(image_id) if IMAGE_ID.fullmatch(image_id) else None
    if image is None or image["Id"] != image_id:
        raise SecurityError(failure)
    return image_id


def _label_options(labels: dict[str, str]) -> list[str]:
    return [arg for key, value in labels.items() for arg in ("--label", f"{_LABEL}{key}={value}")]


def _bind(engine: _container_base.BaseEngine, owner: str, image_id: str, failure: str) -> tuple[str, bool]:
    tag = f"localhost/legion-{owner.removeprefix('sha256:')}:{image_id.removeprefix('sha256:')}"
    image = engine.inspect(image_id)
    if image is None or image["Id"] != image_id:
        raise SecurityError(failure)
    bound = engine.inspect(tag)
    created = bound is None
    if created:
        if engine._run("image", "tag", image_id, tag).exit_code:
            raise SecurityError(failure)
        bound = engine.inspect(tag)
    if bound is None or bound["Id"] != image_id:
        raise SecurityError(failure)
    return tag, created


def _remove_tool_handle(engine: _container_base.BaseEngine, tag: str, image_id: str, progress: Callable[[str], None]) -> None:
    try:
        image = engine.inspect(tag)
        if image is not None and image["Id"] == image_id and engine._run("image", "rm", "--no-prune", tag).exit_code:
            raise SecurityError("Docker refused to remove the build handle")
    except SecurityError:
        progress(f"Warning: could not remove the build handle for {image_id}.")


def _collect(engine: _container_base.BaseEngine, selected: _Selection, current: str, progress: Callable[[str], None]) -> None:
    labels = {key: value for key, value in selected.filters.items() if key != "selection"} | {"family": selected.family}
    try:
        older_ids = _image_ids(engine, labels)
    except SecurityError:
        progress("Warning: could not check for older Legion images.")
        return
    for id in older_ids:
        if id == current:
            continue
        try:
            image = engine.inspect(id)
            if image is None or image["Id"] != id or image.get("RepoTags") or image.get("RepoDigests"):
                continue
            evidence = _labels(image)
            if not labels.items() <= evidence.items() or not _valid_final(evidence):
                continue
            if engine._run("image", "rm", "--no-prune", id).exit_code:
                raise SecurityError("Docker refused to remove the image")
        except SecurityError:
            progress(f"Warning: could not remove the older Legion image {id}.")


def _prepare(
    engine: _container_base.BaseEngine,
    selected: _Selection,
    base_files: dict[str, bytes],
    base_digest: str,
    installer: bytes,
    fixed: dict[str, bytes],
    name: str,
    signin: bool,
    progress: Callable[[str], None],
) -> dict[str, object]:
    tool, version, owner = selected.tool, selected.version, selected.filters["owner"]
    subject = f"the default {tool} image" if signin else f"{name} for {tool}"
    progress(f"Preparing {subject} ({version or 'latest'})…")
    base_id = selected.base_id
    base_failure = f"Review {name} and run legion container lock {name} again." if base_id else "Could not build the default Legion base; check Docker and its network access."
    if base_id is None:
        labels = _base_labels(owner, engine, base_digest)
        bases = _images(engine, labels)
        base_id = str(bases[0]["Id"]) if bases else _build(engine, base_files, _label_options(labels), base_failure)
    # Keep the base handle. Removing the only tag of a locked, untagged base can remove the base itself.
    base_tag, _ = _bind(engine, owner, base_id, base_failure)
    install_failure = f"Could not install {tool} {version} in the image." if version else f"Could not install the latest {tool} in the image."
    # Override inherited base labels so the intermediate cannot be selected as the shared base.
    options = ["--build-arg", f"BASE_IMAGE={base_tag}", "--build-arg", f"TOOL_VERSION={version or ''}", *_label_options({"kind": "tool"})]
    if version is None:
        options.append("--no-cache")
    tool_id = _build(engine, {"Dockerfile": installer}, options, install_failure)
    check = engine._run(
        "run",
        "--rm",
        "--pull=never",
        "--platform",
        engine.platform,
        "--network=none",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--entrypoint",
        "/usr/bin/env",
        tool_id,
        "-i",
        "HOME=/root",
        "PATH=/usr/local/bin:/usr/bin:/bin",
        "DISABLE_AUTOUPDATER=1",
        f"/usr/local/bin/{tool}",
        "--version",
    )
    match = _OUTPUT[tool].fullmatch(check.output) if not check.exit_code and len(check.output) <= 512 else None
    if match is None or (version is not None and match[1] != version):
        raise SecurityError(f"The image did not verify {tool} {version or 'latest'}.")
    actual = match[1]
    labels = selected.labels(base_id, actual)
    fixed_failure = "Could not verify the Legion member image; check the base requirements."
    tool_tag, created = _bind(engine, owner, tool_id, fixed_failure)
    try:
        image_id = _build(engine, fixed, ["--build-arg", f"BASE_IMAGE={tool_tag}", *_label_options(labels)], fixed_failure)
    finally:
        if created:
            _remove_tool_handle(engine, tool_tag, tool_id, progress)
    image = engine.inspect(image_id)
    if image is None or image["Id"] != image_id or not labels.items() <= _labels(image).items():
        raise SecurityError(f"Could not verify labels for the {tool} image.")
    if issues := _image_issues(image):
        raise SecurityError("; ".join(issues))
    return image


def _progress(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def preflight(
    definition: Path | None = None,
    *,
    home: Path,
    tool: str,
    recipe: ToolchainRecipe | None = None,
    name: str = "default",
    repo: Path | None = None,
    worktree: Path | None = None,
    signin: bool = False,
    progress: Callable[[str], None] = _progress,
) -> Container:

    definition = DEFINITION if definition is None else definition
    if issues := definition_issues(definition):
        raise SecurityError("; ".join(issues))
    devcontainer = _required("devcontainer")
    engine = _container_base.BaseEngine()
    record: container_environments.LockRecord | None = None
    if name != "default":
        assert repo is not None
        record = container_environments.locked_base(home, repo, name, engine, worktree=worktree)
    base_id = record.base_image_id if record else None
    base_files = {} if record else _base_files(definition, recipe)
    base = base_id or _inputs_digest(base_files)
    installer = tool_dockerfile(tool).read_bytes()
    fixed = _fixed_inputs(definition)
    owner = container_environments.repository_key(home)
    selected = _selection(owner, engine, tool, fixed, installer, base, base_id, base_id or (recipe.digest if recipe else "default"))
    image = _current_image(engine, selected)
    if image is None:
        guard = _home.run_folder(home) / f"container-build-{_fingerprint(engine.id).removeprefix('sha256:')}.lock"
        guard.parent.mkdir(parents=True, exist_ok=True)
        try:
            with FileLock(guard, timeout=10):
                engine.require_same_engine()
                image = _current_image(engine, selected)
                if image is None:
                    check_devcontainer(devcontainer)
                    del fixed["devcontainer.json"]
                    image = _prepare(engine, selected, base_files, base, installer, fixed, name, signin, progress)
                    container_environments.check_final_env(image, record, progress)
                    engine.require_same_engine()
                    _collect(engine, selected, str(image["Id"]), progress)
                    progress(f"Prepared {tool} {_labels(image)['version']} ({image['Id']}).")
                    return Container(engine.docker, devcontainer, _selection_tag(selected), str(image["Id"]), engine.endpoint, engine.id)
        except Timeout:
            raise SecurityError("Container image preparation is busy; try again.") from None
    container_environments.check_final_env(image, record, progress)
    return Container(engine.docker, devcontainer, _selection_tag(selected), str(image["Id"]), engine.endpoint, engine.id)


def _selection_tag(selected: _Selection) -> str:
    return f"legion-member:{selected.filters['selection'].removeprefix('sha256:')}"
