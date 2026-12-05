# Finish Dev Container startup even if the detached member runner is lost.

import json
import sys
import threading
import time
from pathlib import Path

from filelock import Timeout

from legion.core import _home, _stop_event
from legion.core._atomic_write import atomic_write_bytes
from legion.services.dispatch import _contained, _journal
from legion.services.dispatch._contained_engine import (
    CONTAINER_ID,
    UP_RESULT,
    UP_SECONDS,
    WARM_LABEL,
    Owner,
)
from legion.services.dispatch._security import SecurityError


def up(home: Path, id: str) -> None:
    row = _journal.get(home, id)
    if row is None:
        return
    request, launch = json.loads(row["request"]), json.loads(row["launch"])
    owner = Owner.from_launch(launch)
    root = Path(request["temp"]) / f"contained-{owner.token}"
    if not _home.owner_path_safe(root, Path(request["worktree"])):
        return
    try:
        result = {"error": "the Contained launch stopped before startup"}
        with owner.lock(home):
            if not _stop_event.stop_raised(home, launch_id=launch["launch_id"]) and _journal.record_container(home, id):
                result = _start(root, launch["devcontainer"], owner, launch.get("warm_key", ""))
    except (OSError, SecurityError, Timeout, ValueError) as error:
        result = {"error": str(error)}
    atomic_write_bytes(root / UP_RESULT, json.dumps(result).encode("utf-8"))


def _start(root: Path, devcontainer: str, owner: Owner, warm: str) -> dict[str, str]:
    owner.require_engine()
    env = owner.environment()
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
    if warm:
        command += ["--id-label", f"{WARM_LABEL}={warm}"]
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


def idle(home: Path, id: str) -> None:
    stopped = threading.Event()
    with _stop_event.registered(home, stopped.set):
        while not stopped.is_set() and (row := _journal.get(home, id)) is not None:
            launch = json.loads(row["launch"])
            deadline = launch.get("container_idle")
            if deadline is None:
                if row["state"] != "running" or not launch.get("container_pending"):
                    return
            elif deadline <= time.time():
                try:
                    _journal.stop_idle_container(home, id, expired=True)
                except _journal.DispatchError:
                    stopped.wait(10)
                else:
                    return
            stopped.wait(2)


if __name__ == "__main__":
    if sys.argv[3:] == ["idle"]:
        idle(Path(sys.argv[1]), sys.argv[2])
    else:
        up(Path(sys.argv[1]), sys.argv[2])
