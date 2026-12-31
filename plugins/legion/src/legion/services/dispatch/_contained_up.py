# Finish Dev Container startup even if the detached member runner is lost.

import json
import sys
from pathlib import Path

from filelock import Timeout

from legion.core import _stop_event
from legion.core._atomic_write import atomic_write_bytes
from legion.services.dispatch import _contained, _journal
from legion.services.dispatch._contained_engine import (
    CONTAINER_ID,
    UP_RESULT,
    UP_SECONDS,
    Owner,
    run_folder,
)
from legion.services.dispatch._security import SecurityError


def up(home: Path, id: str) -> None:
    row = _journal.get(home, id)
    if row is None:
        return
    launch = json.loads(row["launch"])
    owner = Owner.from_launch(launch)
    root = run_folder(home, launch)
    try:
        result = {"error": "the Contained launch stopped before startup"}
        with owner.lock(home):
            if not _stop_event.stop_raised(home) and _journal.record_container(home, id):
                result = _start(root, launch["devcontainer"], owner, launch["image"])
    except (OSError, SecurityError, Timeout, ValueError) as error:
        result = {"error": str(error)}
    atomic_write_bytes(root / UP_RESULT, json.dumps(result).encode("utf-8"))


def _start(root: Path, devcontainer: str, owner: Owner, image_id: str) -> dict[str, str]:
    owner.require_engine()
    env = owner.environment()
    image = _contained.inspect_image(owner.docker, owner.endpoint, image_id, env) if _contained.IMAGE_ID.fullmatch(image_id) else None
    if image is None or image.get("Id") != image_id:
        raise SecurityError("The admitted container image is unavailable. Start a fresh dispatch.")
    env["DOCKER_CONFIG"] = str(root / "docker-config")
    command = [
        devcontainer,
        "up",
        "--docker-path",
        str(owner.docker),
        "--workspace-folder",
        str(root / "workspace"),
        "--config",
        str(root / "devcontainer.json"),
        "--id-label",
        owner.label,
        "--default-user-env-probe",
        "none",
        "--skip-post-create",
    ]
    # Keep the ownership lock until the CLI has finished issuing Docker requests.
    started = _contained.run(command, UP_SECONDS, env=env, cwd=root)
    try:
        reply = json.loads(started.output)
        id = reply["containerId"]
        if started.exit_code == 0 and reply["outcome"] == "success" and CONTAINER_ID.fullmatch(id):
            return {"id": id}
    except (KeyError, TypeError, ValueError):
        pass
    return {"error": "the Dev Container CLI did not return a successful startup with a full container ID"}


if __name__ == "__main__":
    with _journal.runner_waits():
        up(Path(sys.argv[1]), sys.argv[2])
