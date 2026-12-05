# The fake docker and devcontainer: they log each call and answer from files in FAKE_STATE.

import json
import os
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

SESSION = "13131313-1313-1313-1313-131313131313"
state = Path(os.environ["FAKE_STATE"])
name, *args = sys.argv[1:]


def value(flag: str) -> str:
    return args[args.index(flag) + 1]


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
        (state / f"{id}.container").write_text(json.dumps({"Config": {"Labels": {label: token}}}), encoding="utf-8")
        time.sleep(5)
    config = json.loads(Path(value("--config")).read_text(encoding="utf-8"))
    image = json.loads((state / "image.json").read_text(encoding="utf-8"))
    record = {
        "Id": id,
        "Image": config["image"],
        "Config": {"User": config["containerUser"], "Labels": {label: token}},
        "HostConfig": {
            "CapDrop": ["ALL"],
            "SecurityOpt": ["no-new-privileges"],
            "NetworkMode": "bridge",
            "PidMode": "",
            "IpcMode": "private",
            "UTSMode": "",
            "UsernsMode": "",
            "CgroupnsMode": "private",
        },
        "State": {"Running": True},
        "NetworkSettings": {"Ports": {}},
        "Mounts": [mount(item) for item in [config["workspaceMount"], *config["mounts"]]],
    }
    assert record["Image"] == image["Id"]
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


def member() -> None:
    tool = next(word for word in args if word.startswith("/usr/local/bin/"))
    position = args.index(tool)
    record = json.loads((state / f"{args[position - 1]}.container").read_text(encoding="utf-8"))
    mounts = {item["Destination"]: Path(item["Source"]) for item in record["Mounts"]}
    stdin = sys.stdin.buffer.read()
    (state / "member.json").write_text(
        json.dumps({"argv": args, "stdin": stdin.decode("utf-8"), "brief": mounts["/work/in/brief.md"].read_text(encoding="utf-8"), "mounts": record["Mounts"]}),
        encoding="utf-8",
    )
    print(json.dumps({"type": "result", "session_id": SESSION, "result": "guest fallback"}) if tool.endswith("/claude") else "guest stdout", flush=True)
    print(f"session id: {SESSION}", file=sys.stderr, flush=True)
    (state / "member-entered").touch()
    wait_for_release("hold-member")
    out = mounts["/work/out"]
    (out / "report.md").write_text("guest report\n", encoding="utf-8")
    if (state / "hardlink-report").exists():
        (out / "report-alias.md").hardlink_to(out / "report.md")
    if tool.endswith("/codex"):
        (out / "report.md.last.md").write_text("guest fallback\n", encoding="utf-8")
        sessions = mounts["/member/account"] / "sessions"
        sessions.mkdir(exist_ok=True)
        metadata = {"type": "session_meta", "payload": {"id": SESSION}}
        reading = {"timestamp": datetime.now(UTC).isoformat(), "payload": {"rate_limits": {"primary": {"used_percent": 12, "window_minutes": 300}}}}
        (sessions / f"rollout-0-{SESSION}.jsonl").write_text(json.dumps(metadata) + "\n" + json.dumps(reading) + "\n", encoding="utf-8")
    repo = mounts["/work/repo"]
    if not (state / "no-commit").exists() and any(item["Destination"] == "/work/repo" and item["RW"] for item in record["Mounts"]):
        git(repo, "commit", "--quiet", "--allow-empty", "-m", "guest result")
    if (state / "fail-member").exists():
        raise SystemExit(7)


def git(repo: Path, *words: str) -> None:
    program = shutil.which("git")
    assert program is not None
    subprocess.run([program, "-C", str(repo), "-c", "core.longpaths=true", *words], stdin=subprocess.DEVNULL, check=True)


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
    print("replacement-engine" if (state / "engine-replaced").exists() else "fixture-engine")
elif args[:2] == ["image", "inspect"]:
    if args[2] != image["Id"]:
        print("Error: No such image", file=sys.stderr)
        raise SystemExit(1)
    print(json.dumps([image]))
elif args[:1] == ["build"]:
    if (state / "fail-build").exists():
        print("build failed", file=sys.stderr)
        raise SystemExit(1)
    Path(value("--iidfile")).write_text(image["Id"], encoding="utf-8")
elif args[:1] == ["inspect"]:
    inspect()
elif args[:1] == ["ps"]:
    label, token = value("--filter").removeprefix("label=").split("=", 1)
    for path in state.glob("*.container"):
        if json.loads(path.read_text(encoding="utf-8"))["Config"]["Labels"].get(label) == token:
            print(path.stem)
elif args[:1] == ["rm"]:
    (state / f"{args[-1]}.container").unlink()
elif args[:1] == ["exec"] and "/bin/sh" in args:
    raise SystemExit(1 if (state / "missing-guest-tool").exists() else 0)
elif args[:3] == ["exec", "--user", "member"] and args[4:7] == ["git", "-C", "/work/repo"]:
    record = json.loads((state / f"{args[3]}.container").read_text(encoding="utf-8"))
    mounts = {item["Destination"]: Path(item["Source"]) for item in record["Mounts"]}
    words = [str(mounts["/work/out"] / "result.bundle") if word == "/work/out/result.bundle" else word for word in args[7:]]
    git(mounts["/work/repo"], *words)
elif args[:1] == ["exec"]:
    member()
else:
    raise SystemExit(2)
