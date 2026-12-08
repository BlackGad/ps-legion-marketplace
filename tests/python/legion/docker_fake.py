# The fake docker and devcontainer: they log each call and answer from files in FAKE_STATE.

import hashlib
import json
import os
import shutil
import sys
import tarfile
import time
from collections.abc import Callable
from pathlib import Path

state = Path(os.environ["FAKE_STATE"])
name, *args = sys.argv[1:]


def value(flag: str) -> str:
    return args[args.index(flag) + 1]


def image_path(image_id: str) -> Path:
    return state / "images" / image_id.replace(":", "-")


def image_alias(reference: str) -> Path:
    return state / hashlib.sha256(reference.encode()).hexdigest()


def record_image(image: dict) -> None:
    image_path(image["Id"]).write_text(json.dumps(image), encoding="utf-8")


def wait_for_release(marker: str) -> None:
    deadline = time.monotonic() + 45
    while (state / marker).exists() and time.monotonic() < deadline:
        time.sleep(0.02)


def mount(text: str) -> dict:
    fields = dict(word.split("=", 1) for word in text.split(",") if "=" in word)
    return {"Type": fields["type"], "Source": fields["source"], "Destination": fields["target"], "RW": "readonly" not in text.split(","), "Propagation": "rprivate"}


def up() -> None:
    (state / "up-endpoint").write_text(os.environ["DOCKER_HOST"], encoding="utf-8")
    label, token = value("--id-label").split("=", 1)
    id = token * 2
    if (state / "hang-up").exists():
        (state / f"{id}.container").write_text(json.dumps({"Id": id, "Config": {"Labels": {label: token}}, "State": {"Running": True}}), encoding="utf-8")
        time.sleep(5)
    config = json.loads(Path(value("--config")).read_text(encoding="utf-8"))
    labels = dict(args[index + 1].split("=", 1) for index, word in enumerate(args) if word == "--id-label")
    record = {
        "Id": id,
        "Image": config["image"],
        "Config": {"User": config["containerUser"], "Labels": labels},
        "HostConfig": {
            "CapDrop": ["ALL"],
            "CapAdd": [word.split("=", 1)[1] for word in config["runArgs"] if word.startswith("--cap-add=")],
            "RestartPolicy": {"Name": "no"},
            "Runtime": next(word.split("=", 1)[1] for word in config["runArgs"] if word.startswith("--runtime=")),
            "SecurityOpt": ["no-new-privileges"],
            "NetworkMode": "bridge",
            "PidMode": "",
            "IpcMode": "private",
            "UTSMode": "",
            "UsernsMode": "",
            "CgroupnsMode": "private",
        },
        "State": {"Running": True},
        "NetworkSettings": {"Ports": {}, "Networks": {"bridge": {}}},
        "Mounts": [mount(item) for item in [config["workspaceMount"], *config.get("mounts", [])]],
    }
    assert image_path(record["Image"]).is_file()
    (state / "up-entered").touch()
    wait_for_release("hold-before-create")
    (state / f"{id}.container").write_text(json.dumps(record), encoding="utf-8")
    (state / "up-created").touch()
    wait_for_release("hold-after-create")
    returned = (state / "up-return-id").read_text(encoding="utf-8") if (state / "up-return-id").exists() else id
    print(json.dumps({"outcome": "success", "containerId": returned}))


def inspect() -> None:
    path = state / f"{args[-1]}.container"
    if not path.is_file():
        raise SystemExit(1)
    record = json.loads(path.read_text(encoding="utf-8"))
    overrides = state / "inspect-overrides.json"
    if overrides.is_file():
        for key, value in json.loads(overrides.read_text(encoding="utf-8")).items():
            current = record
            *parents, field = key.split(".")
            for parent in parents:
                current = current[int(parent)] if isinstance(current, list) else current[parent]
            current[field] = value
    print(json.dumps([record]))


def remove_readonly(function: Callable[[str], object], path: str, error: BaseException) -> None:
    if function is not os.unlink or not isinstance(error, PermissionError):
        raise error
    Path(path).chmod(0o600)
    Path(path).parent.chmod(0o700)
    function(path)


with (state / "calls.jsonl").open("a", encoding="utf-8") as log:
    log.write(json.dumps([name, *args]) + "\n")
if args[:1] == ["--host"]:
    args = args[2:]
image = json.loads((state / "image.json").read_text(encoding="utf-8"))
if name == "devcontainer" and args[:1] == ["up"]:
    up()
elif name == "devcontainer":
    print("0.0.0")
elif (state / "offline").exists():
    raise SystemExit(1)
elif args[:2] == ["context", "inspect"]:
    print((state / "endpoint").read_text(encoding="utf-8") if (state / "endpoint").exists() else "unix:///var/run/docker.sock")
elif args[:1] == ["info"]:
    change = state / "change-recipe"
    if change.is_file():
        Path(change.read_text(encoding="utf-8")).write_bytes(b"changed after admission\n")
        change.unlink()
    engine = "replacement-engine" if (state / "engine-replaced").exists() else "fixture-engine"
    if ".OSType" in value("--format"):
        mode = state / "engine-os"
        print(mode.read_text(encoding="utf-8") if mode.exists() else "linux", "x86_64", engine)
    else:
        print(engine)
elif args[:2] == ["image", "inspect"]:
    alias = image_alias(args[2])
    path = image_path(alias.read_text(encoding="utf-8") if alias.is_file() else args[2])
    if not path.is_file():
        print("Error: No such image", file=sys.stderr)
        raise SystemExit(1)
    image = json.loads(path.read_text(encoding="utf-8"))
    retag = state / "retag"
    if args[2].startswith("legion-member:") and retag.is_file():
        image["Id"] = retag.read_text(encoding="utf-8")
    print(json.dumps([image]))
elif args[:1] == ["build"]:
    if args[-1] == "-":
        with tarfile.open(fileobj=sys.stdin.buffer, mode="r|*") as context:
            files = {}
            for entry in context:
                content = context.extractfile(entry) if entry.isfile() else None
                files[entry.name] = content.read() if content is not None else None
        capture = {
            "dockerfile": files[value("--file")].decode("utf-8"),
            "files": sorted(files),
            "secret_names": sorted(name for name in os.environ if name.endswith("_TOKEN")),
        }
    else:
        context_path = Path(args[-1])
        script = context_path / "toolchain.sh"
        capture = {
            "dockerfile": Path(value("--file")).read_text(encoding="utf-8"),
            "files": sorted(path.relative_to(context_path).as_posix() for path in context_path.rglob("*") if path.is_file()),
            "script": script.read_bytes().decode("utf-8") if script.is_file() else None,
        }
    builds_file = state / "build.json"
    builds = json.loads(builds_file.read_text(encoding="utf-8")) if builds_file.exists() else []
    builds_file.write_text(json.dumps([*builds, capture]), encoding="utf-8")
    if (state / "fail-build").exists():
        print((state / "fail-build").read_text(encoding="utf-8") or "build failed", file=sys.stderr)
        raise SystemExit(1)
    Path(value("--iidfile")).write_text(image["Id"], encoding="utf-8")
    record_image(image)
    if "--tag" in args:
        image_alias(value("--tag")).write_text(image["Id"], encoding="utf-8")
elif args[:1] == ["pull"]:
    reference = args[-1]
    image["RepoDigests"] = [reference]
    record_image(image)
    image_alias(reference).write_text(image["Id"], encoding="utf-8")
elif args[:1] == ["run"] and args[-2:] == ["-s", "base"]:
    assert image_path(args[-3]).is_file()
    assert b"check_base" in sys.stdin.buffer.read()
    check = state / "base-check"
    if check.is_file():
        missing = check.read_text(encoding="utf-8")
        if missing == "POSIX shell":
            print('exec: "/bin/sh": no such file or directory', file=sys.stderr)
            raise SystemExit(127)
        print(missing)
        raise SystemExit(1)
elif args[:1] == ["inspect"]:
    inspect()
elif args[:1] == ["stop"]:
    id = args[-1]
    path = state / f"{id}.container"
    record = json.loads(path.read_text(encoding="utf-8"))
    if (state / "fail-stop").exists():
        raise SystemExit(1)
    (state / "stop-entered").touch()
    wait_for_release("hold-stop")
    pid_file = state / f"{id}.writer"
    if pid_file.is_file():
        import psutil

        try:
            process = psutil.Process(int(pid_file.read_text(encoding="ascii")))
            process.kill()
        except (psutil.NoSuchProcess, psutil.ZombieProcess):
            pass
    record["State"]["Running"] = False
    path.write_text(json.dumps(record), encoding="utf-8")
    (state / "stop-completed").touch()
    wait_for_release("hold-after-stop")
    if (state / "lose-stop-reply").exists():
        raise SystemExit(1)
elif args[:1] == ["ps"]:
    key, _, value_filter = value("--filter").partition("=")
    for path in state.glob("*.container"):
        if key == "id":
            matches = path.stem == value_filter
        else:
            label, _, token = value_filter.partition("=")
            matches = json.loads(path.read_text(encoding="utf-8"))["Config"]["Labels"].get(label) == token
        if matches:
            print(path.stem)
elif args[:1] == ["rm"]:
    if (state / "fail-remove").exists():
        raise SystemExit(1)
    (state / f"{args[-1]}.container").unlink()
    if (state / args[-1][:8]).is_dir():
        shutil.rmtree(state / args[-1][:8], onexc=remove_readonly)
elif args[:1] == ["exec"] and "/bin/sh" in args:
    raise SystemExit(1 if (state / "missing-guest-tool").exists() else 0)
elif args[:1] == ["exec"] and "/opt/legion/guest.py" in args and "probe" in args:
    from limits_fake_cli import metadata

    fixture = state / "probe.json"
    if not fixture.is_file():
        raise SystemExit(1)
    tool = "codex" if "/usr/local/bin/codex" in args else "claude"
    os.environ["LEGION_FAKE_LOG"] = str(state)
    raise SystemExit(metadata(tool, str(fixture)))
elif args[:1] == ["exec"] and "/opt/legion/guest.py" in args:
    from docker_guest_fake import helper

    helper()
elif args[:1] == ["cp"]:
    from docker_guest_fake import copy_result

    copy_result()
else:
    raise SystemExit(2)
