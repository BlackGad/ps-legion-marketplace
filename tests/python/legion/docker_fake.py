# The fake docker and devcontainer: they log each call and answer from files in FAKE_STATE.

import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import IO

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
    labels = dict(args[index + 1].split("=", 1) for index, word in enumerate(args) if word == "--id-label")
    record = {
        "Id": id,
        "Image": config["image"],
        "Config": {"User": config["containerUser"], "Labels": labels},
        "HostConfig": {
            "CapDrop": ["ALL"],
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


def guest_paths(id: str, token: str) -> Path:
    # Keep the fake's host Git paths short enough for Git for Windows.
    return state / id[:8] / token[:8]


def member(id: str, token: str, commit: str, name: str, email: str) -> None:
    tool = next(word for word in args if word.startswith("/usr/local/bin/"))
    record = json.loads((state / f"{id}.container").read_text(encoding="utf-8"))
    mounts = {item["Destination"]: Path(item["Source"]) for item in record["Mounts"]}
    root = guest_paths(id, token)
    repo, out, brief = root / "repo", root / "out", root / "brief.md"
    repo.mkdir()
    out.mkdir()
    git(repo, "init", "--quiet", "--object-format=" + ("sha1" if len(commit) == 40 else "sha256"))
    git(repo, "fetch", "--quiet", str(root.parent / "mirror"), "refs/heads/admitted")
    git(repo, "switch", "--quiet", "-c", "legion-result", commit)
    git(repo, "config", "user.name", name)
    git(repo, "config", "user.email", email)
    workdir = f"/work/runs/{token}/repo"
    stdin = sys.stdin.buffer.read()
    inbox = root / "inbox"
    inbox_env = next((word.removeprefix("LEGION_INBOX=") for word in args if word.startswith("LEGION_INBOX=")), None)
    details = {
        "argv": args,
        "stdin": stdin.decode("utf-8"),
        "brief": brief.read_text(encoding="utf-8"),
        "mounts": record["Mounts"],
        "container": id,
        "workdir": workdir,
        "commit": git(repo, "rev-parse", "HEAD").strip(),
        "inbox": inbox_env,
        "inbox_exists": inbox.is_dir(),
        "inbox_files": {file.name: file.read_bytes().hex() for file in inbox.iterdir()} if inbox_env else {},
    }
    (state / "member.json").write_text(json.dumps(details), encoding="utf-8")
    invalid = state / "invalid-session"
    session = invalid.read_text(encoding="utf-8") if invalid.exists() else SESSION
    print(json.dumps({"type": "result", "session_id": session, "result": "guest fallback"}) if tool.endswith("/claude") else "guest stdout", flush=True)
    print(f"session id: {session}", file=sys.stderr, flush=True)
    later = state / "later-session"
    if later.is_file():
        print(f"session id: {later.read_text(encoding='utf-8')}", file=sys.stderr, flush=True)
    for name, stream in (("emit-out", sys.stdout), ("emit-err", sys.stderr)):
        if (state / name).exists():
            stream.write((state / name).read_text(encoding="utf-8"))
            stream.flush()
    (state / "member-entered").touch()
    wait_for_release("hold-member")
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
    if not (state / "no-commit").exists():
        proposal = state / "Dockerfile.legion"
        if proposal.is_file():
            (repo / proposal.name).write_bytes(proposal.read_bytes())
            git(repo, "add", "--", proposal.name)
        if (state / "review-writes").exists():
            (repo / "review-commit.txt").touch()
            git(repo, "add", "review-commit.txt")
            (repo / "review-untracked.txt").touch()
            (out / "extra.txt").touch()
            (out / "result.bundle").write_text("unexpected review output\n", encoding="utf-8")
        git(repo, "commit", "--quiet", "--allow-empty", "-m", "guest result")
    (root / ".exited").touch()
    if (state / "fail-member").exists():
        raise SystemExit(7)


def git(repo: Path, *words: str) -> str:
    program = shutil.which("git")
    assert program is not None
    return subprocess.check_output([program, "-C", str(repo), "-c", "core.longpaths=true", *words], stdin=subprocess.DEVNULL, text=True)


def remove_readonly(function: Callable[[str], object], path: str, error: BaseException) -> None:
    if function is not os.unlink or not isinstance(error, PermissionError):
        raise error
    Path(path).chmod(0o600)
    function(path)


def unpack_stage(root: Path) -> None:
    entries = []
    source: IO[bytes] = sys.stdin.buffer
    if (state / "slow-stage").exists():
        prefix = bytearray()
        for _ in range(8):
            prefix.extend(os.read(source.fileno(), 512))
            time.sleep(4)
        source = io.BytesIO(prefix + source.read())
    with tarfile.open(fileobj=source, mode="r|") as incoming:
        for entry in incoming:
            entries.append({key: getattr(entry, key) for key in ("name", "size", "mode", "uid", "gid", "uname", "gname", "pax_headers")})
            incoming.extract(entry, root, filter="data")
    if (state / "delay-stage-after-eof").exists():
        source.read()
        time.sleep(35)
    (state / "stage.json").write_text(json.dumps(entries), encoding="utf-8")


def helper() -> None:
    index = args.index("/opt/legion/guest.py")
    id = args[index - 3]
    action, token, *options = args[index + 1 :]
    root = guest_paths(id, token)
    if action == "stage":
        (state / "stage-entered").touch()
        wait_for_release("hold-stage")
        root.mkdir(parents=True)
        unpack_stage(root)
        if (state / "fail-stage").exists():
            raise SystemExit((state / "fail-stage").read_text(encoding="utf-8"))
        mirror = root.parent / "mirror"
        bundle = root / "input.bundle"
        if bundle.is_file():
            if not mirror.exists():
                mirror.mkdir()
                git(mirror, "init", "--quiet", "--bare", "--object-format=" + ("sha1" if len(options[0]) == 40 else "sha256"))
                git(mirror, "config", "core.longpaths", "true")
            # Like the real helper, fetch the sole advertised ref under the stable mirror name.
            program = shutil.which("git")
            assert program is not None
            ref = subprocess.check_output([program, "bundle", "list-heads", str(bundle)], text=True).split()[1]
            git(mirror, "fetch", "--quiet", str(bundle), f"+{ref}:refs/heads/admitted")
            bundle.unlink()
    elif action == "member":
        member(id, token, *options[:3])
    elif action == "collect":
        assert (root / ".exited").is_file()
        with tarfile.open(fileobj=sys.stdout.buffer, mode="w|") as archive:
            for filename in options:
                path = root / "out" / filename
                if path.is_file():
                    if path.stat().st_nlink != 1:
                        sys.exit("the Contained output is not a bounded regular file")
                    archive.add(path, arcname=filename)
    elif action == "cleanup":
        pass
    elif action == "discard":
        shutil.rmtree(root, onexc=remove_readonly)
    else:
        raise SystemExit(2)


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
    print("replacement-engine" if (state / "engine-replaced").exists() else "fixture-engine")
elif args[:2] == ["image", "inspect"]:
    if args[2] != image["Id"] and not (state / args[2].replace(":", "-")).is_file():
        print("Error: No such image", file=sys.stderr)
        raise SystemExit(1)
    retag = state / "retag"
    if args[2].startswith("legion-member:") and retag.is_file():
        image["Id"] = retag.read_text(encoding="utf-8")
    print(json.dumps([image]))
elif args[:1] == ["build"]:
    context = Path(args[-1])
    capture = {
        "dockerfile": Path(value("--file")).read_text(encoding="utf-8"),
        "files": sorted(path.relative_to(context).as_posix() for path in context.rglob("*") if path.is_file()),
        "script": (context / "toolchain.sh").read_bytes().decode("utf-8") if (context / "toolchain.sh").is_file() else None,
    }
    (state / "build.json").write_text(json.dumps(capture), encoding="utf-8")
    if (state / "fail-build").exists():
        print((state / "fail-build").read_text(encoding="utf-8") or "build failed", file=sys.stderr)
        raise SystemExit(1)
    Path(value("--iidfile")).write_text(image["Id"], encoding="utf-8")
    (state / value("--tag").replace(":", "-")).touch()
elif args[:1] == ["inspect"]:
    inspect()
elif args[:1] in (["start"], ["stop"]):
    operation, id = args[0], args[-1]
    path = state / f"{id}.container"
    record = json.loads(path.read_text(encoding="utf-8"))
    if (state / f"fail-{operation}").exists():
        raise SystemExit(1)
    assert record["State"]["Running"] == (operation == "stop")
    record["State"]["Running"] = operation == "start"
    path.write_text(json.dumps(record), encoding="utf-8")
elif args[:1] == ["ps"]:
    label, token = value("--filter").removeprefix("label=").split("=", 1)
    for path in state.glob("*.container"):
        if json.loads(path.read_text(encoding="utf-8"))["Config"]["Labels"].get(label) == token:
            print(path.stem)
elif args[:1] == ["rm"]:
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
    helper()
elif args[:3] == ["exec", "--user", "member"] and args[4:6] == ["git", "-C"]:
    root = guest_paths(args[3], args[6].split("/")[3])
    words = [str(root / "out" / "result.bundle") if word.endswith("/out/result.bundle") else word for word in args[7:]]
    print(git(root / "repo", *words), end="")
else:
    raise SystemExit(2)
