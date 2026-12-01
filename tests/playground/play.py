"""Disposable containers for the Legion playground (see README.md)."""

import argparse
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import IO

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "legion" / "src"))
from legion.core._home import owner_path_safe, resolve_directory  # noqa: E402

OS_NAMES = ("linux", "windows")
IMAGES = {name: f"legion-playground:{name}" for name in OS_NAMES}
WORK = {"linux": "/work", "windows": "C:\\work"}
KEEP_ALIVE = {"linux": ["sleep", "infinity"], "windows": ["ping", "-t", "localhost"]}
SWITCH_FLAG = {"linux": "-SwitchLinuxEngine", "windows": "-SwitchWindowsEngine"}
CONTAINER_LIMIT = {"linux": 3, "windows": 1}
CODEX_LOGIN = "codex-auth"
SECRET_FILES = {"claude-token": "claude-token", CODEX_LOGIN: "codex/auth.json"}
USAGE_LABEL = "legion.playground.usage"
OVERSEER_LABEL = "legion.playground.overseer"
CREDENTIAL_LABEL = "legion.playground.sha256."
OVERSEERS = ("claude", "codex")
AGENTS = "/home/owner/.legion/agents"
RESOURCES = ["--memory", "4g", "--cpus", "2"]
SCAN_HEARTBEAT_SECONDS = 30
GIT_OBJECT = re.compile(r"(.*/objects)/([0-9a-f]{2}/[0-9a-f]{38,62}|pack/pack-[0-9a-f]{40,64}\.pack)")


def secrets_folder() -> Path:
    return project_root() / ".legion" / "temp" / "usage-secrets"


@dataclass
class Intent:
    name: str
    covers: list[str]
    os: str
    budget: int
    text: str
    secrets: list[str]


@dataclass
class Credential:
    content: bytes
    digest: str
    fingerprint: str


def parse_intent(name: str, content: str) -> Intent:
    """Split an intent file into its front matter (covers, os, budget) and its plain text."""
    parts = content.split("---\n", 2)
    if parts[0].strip() or len(parts) < 3:
        raise ValueError(f"{name}: the file must start with a front matter block between --- lines")
    fields = {}
    for line in parts[1].splitlines():
        if line.strip():
            key, _, value = line.partition(":")
            fields[key.strip()] = value.strip()
    covers = [path.strip() for path in fields.get("covers", "").split(",") if path.strip()]
    if not covers:
        raise ValueError(f"{name}: covers lists no path")
    os_name = fields.get("os", "")
    if os_name not in (*OS_NAMES, "both"):
        raise ValueError(f"{name}: os must be linux, windows or both, not '{os_name}'")
    if not fields.get("budget", "").isdigit() or int(fields["budget"]) <= 0:
        raise ValueError(f"{name}: budget must be a positive number of minutes")
    secrets = [secret.strip() for secret in fields.get("secrets", "").split(",") if secret.strip()]
    if set(secrets) - SECRET_FILES.keys():
        raise ValueError(f"{name}: unknown secret in intent")
    return Intent(name, covers, os_name, int(fields["budget"]), parts[2], secrets)


def load_intents(folder: Path) -> list[Intent]:
    return [parse_intent(path.stem, path.read_text(encoding="utf-8")) for path in sorted(folder.glob("*.md"))]


def select(changed: list[str], folder: Path) -> list[Intent]:
    """Return the intents that cover at least one changed path."""
    return [intent for intent in load_intents(folder) if not intent.secrets and any(fnmatch.fnmatch(path, glob) for path in changed for glob in intent.covers)]


def docker(*args: str, check: bool = True) -> str:
    result = subprocess.run(["docker", *args], stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False)  # noqa: S603, S607
    if check and result.returncode != 0:
        raise SystemExit(f"docker {' '.join(args)} failed:\n{result.stderr.strip()}")
    return result.stdout.strip()


def docker_mode() -> str:
    return docker("version", "--format", "{{.Server.Os}}", check=False)


def ensure_mode(os_name: str, switch: bool) -> None:
    """Stop with a plain message when Docker is in the other mode; switch only when asked."""
    if docker_mode() == os_name:
        return
    if not switch:
        raise SystemExit(f"Docker is not in {os_name} mode. Run again with --switch to switch it.")
    cli = Path(os.environ.get("PROGRAMFILES", "")) / "Docker" / "Docker" / "DockerCli.exe"
    if not cli.exists():
        raise SystemExit(f"Cannot switch automatically: {cli} was not found. Switch Docker Desktop to {os_name} containers by hand.")
    subprocess.run([str(cli), SWITCH_FLAG[os_name]], stdin=subprocess.DEVNULL, check=True)  # noqa: S603
    deadline = time.monotonic() + 180
    while docker_mode() != os_name:
        if time.monotonic() > deadline:
            raise SystemExit(f"Docker did not reach {os_name} mode within 3 minutes.")
        time.sleep(3)
    print(f"Docker switched to {os_name} mode.")


def build_image(os_name: str) -> None:
    if docker("image", "inspect", IMAGES[os_name], "--format", "{{.Id}}", check=False):
        return
    print(f"Building {IMAGES[os_name]} (first time only)...", flush=True)
    docker("build", "-t", IMAGES[os_name], "-f", str(HERE / f"Dockerfile.{os_name}"), str(HERE))


def copy_branch(name: str, os_name: str) -> None:
    """Copy the committed branch into the container as a tar stream; nothing is mounted."""
    git = shutil.which("git") or "git"
    archive = subprocess.Popen([git, "archive", "--format=tar", "--prefix=legion/", "HEAD"], cwd=ROOT, stdout=subprocess.PIPE)  # noqa: S603
    copy = subprocess.run(["docker", "cp", "-", f"{name}:{WORK[os_name]}"], stdin=archive.stdout, capture_output=True, check=False)  # noqa: S603, S607
    if archive.stdout:
        archive.stdout.close()
    if archive.wait() != 0 or copy.returncode != 0:
        raise SystemExit(f"Copying the branch into the container failed:\n{copy.stderr.decode(errors='replace').strip()}")


def free_slot(os_name: str) -> str:
    containers = set(docker("ps", "--all", "--filter", f"name=^/legion-play-{os_name}-", "--format", "{{.Names}}").splitlines())
    slots = slot_names(os_name)
    if containers.issuperset(slots):
        maximum = "one Windows playground container" if os_name == "windows" else "three Linux playground containers"
        raise SystemExit(f"Run at most {maximum} at a time. Stop a playground container before starting another.")
    # Docker reserves each slot name so concurrent starts cannot exceed the limit.
    return next(slot for slot in slots if slot not in containers)


def inspect_container(name: str) -> dict:
    return json.loads(docker("inspect", "--type", "container", name))[0]


def bind(source: Path, target: str, *, readonly: bool) -> str:
    if any(character in str(source) for character in (",", '"', "\n", "\r")):
        raise SystemExit("The secret path contains a character Docker cannot use in a bind mount.")
    return f"type=bind,source={source},target={target}" + (",readonly" if readonly else "")


def parse_claude_token(content: bytes) -> bytes:
    token = content.rstrip(b"\r\n")
    if len(token.split()) != 1 or token.strip() != token or token.startswith((b"{", b"\xef\xbb\xbf")) or b"\0" in token:
        raise SystemExit("claude-token must contain the setup-token on one line.")
    return token


def usage_secret_names(overseer: str) -> tuple[str, ...]:
    if overseer not in OVERSEERS:
        raise ValueError("Unknown usage overseer.")
    return (CODEX_LOGIN,) if overseer == "codex" else tuple(SECRET_FILES)


def usage_sources(overseer: str) -> dict[str, Path]:
    folder = secrets_folder()
    if not owner_path_safe(folder, Path(folder.absolute().anchor)):
        raise SystemExit("The secrets folder must use a path without links.")
    resolved = resolve_directory(folder)
    sources = {secret: resolved / SECRET_FILES[secret] for secret in usage_secret_names(overseer)}
    for path in sources.values():
        if not owner_path_safe(path, resolved):
            raise SystemExit("Secret files must use paths without links.")
    return sources


def file_version(info: os.stat_result) -> tuple[int, int, int, int, int]:
    # Windows reports creation time here and stat/fstat can disagree on its precision.
    change_time = info.st_ctime_ns if os.name != "nt" else 0
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, change_time


def read_credentials(sources: dict[str, Path]) -> dict[str, Credential]:
    credentials = {}
    for secret, path in sources.items():
        try:
            with path.open("rb") as stream:
                version = file_version(os.fstat(stream.fileno()))
                content = stream.read()
                if version != file_version(path.stat()):
                    raise SystemExit("safety: failed (credential source changed while being read)")
        except OSError:
            if secret == CODEX_LOGIN:
                raise SystemExit("Codex sign-in is unreadable. Run play.py codex-login.") from None
            raise SystemExit(f"Create the Claude setup-token file at {path}") from None
        digest = hashlib.sha256(content).hexdigest()
        fingerprint = hashlib.sha256(f"{version}:{digest}".encode("ascii")).hexdigest()
        credentials[secret] = Credential(content, digest, fingerprint)
    return credentials


def usage_create_args(sources: dict[str, Path], budget: int, overseer: str = "claude", *, fingerprints: dict[str, str] | None = None) -> list[str]:
    args = [*RESOURCES, "--label", f"{USAGE_LABEL}=1", "--label", f"{OVERSEER_LABEL}={overseer}"]
    for secret, path in sources.items():
        args.extend(("--mount", bind(path, f"/run/secrets/{secret}", readonly=True)))
        if fingerprints is not None:
            args.extend(("--label", f"{CREDENTIAL_LABEL}{secret}={fingerprints[secret]}"))
    return [*args, IMAGES["linux"], "sleep", str(budget * 60 + 120)]


def check_mounts(info: dict, overseer: str) -> None:
    mounts = info.get("Mounts", [])
    expected = {f"/run/secrets/{secret}" for secret in usage_secret_names(overseer)}
    if len(mounts) != len(expected) or {mount["Destination"] for mount in mounts} != expected:
        raise SystemExit("safety: failed (unexpected mounts)")
    if any(mount["Type"] != "bind" or mount["RW"] is not False for mount in mounts):
        raise SystemExit("safety: failed (secret mounts must be read-only binds)")


def prepare_usage(name: str, overseer: str) -> None:
    names = usage_secret_names(overseer)
    shims = " ".join(f"/work/legion/tests/playground/shims/{secret}" for secret in names)
    write_checks = " && ".join(f"! touch -c /run/secrets/{secret} 2>/dev/null" for secret in names)
    read_checks = " && ".join(f"test -r /run/secrets/{secret}" for secret in names)
    docker("exec", "--user", "root", name, "sh", "-c", f"install -d -m 755 /opt/usage && install -m 755 {shims} /opt/usage && {write_checks}")
    docker("exec", name, "sh", "-c", f"{read_checks} && mkdir -p {AGENTS}")
    print("safety: read-only mounts verified")


def start(os_name: str, switch: bool, intent_name: str | None = None, overseer: str | None = None) -> None:
    intent = next((item for item in load_intents(HERE / "intents") if item.name == intent_name), None) if intent_name else None
    if intent_name and not intent:
        raise SystemExit("Unknown playground intent.")
    if intent and intent.os not in (os_name, "both"):
        raise SystemExit("This intent does not support the requested container OS.")
    usage = bool(intent and intent.secrets)
    if overseer and not usage:
        raise SystemExit("--overseer requires an explicit usage intent.")
    overseer = overseer or "claude"
    args = [IMAGES[os_name], *KEEP_ALIVE[os_name]]
    credentials = {}
    if intent and usage:
        if os_name != "linux" or set(intent.secrets) != SECRET_FILES.keys():
            raise SystemExit("The usage intent must declare Linux and the supported usage credentials.")
        sources = usage_sources(overseer)
        credentials = read_credentials(sources)
        if "claude-token" in credentials:
            parse_claude_token(credentials["claude-token"].content)
        fingerprints = {secret: credential.fingerprint for secret, credential in credentials.items()}
        args = usage_create_args(sources, intent.budget, overseer, fingerprints=fingerprints)
    ensure_mode(os_name, switch)
    name = free_slot(os_name)
    build_image(os_name)
    # Hyper-V containers cannot be copied into while running.
    docker("create", "--name", name, *args)
    try:
        copy_branch(name, os_name)
        if usage:
            check_mounts(inspect_container(name), overseer)
        docker("start", name)
        if os_name == "linux" and not usage:
            docker("exec", "--user", "root", name, "chown", "-Rh", "owner", "/work/legion")
        if usage:
            for secret, credential in credentials.items():
                output = docker("exec", name, "sha256sum", f"/run/secrets/{secret}")
                if output.split()[:1] != [credential.digest]:
                    raise SystemExit("safety: failed (mounted credential changed during start)")
            prepare_usage(name, overseer)
    except BaseException:
        docker("rm", "-f", name, check=False)
        raise
    folder = WORK[os_name] + ("/" if os_name == "linux" else "\\") + "legion"
    shell = "bash -lc" if os_name == "linux" else "powershell -NoProfile -Command"
    prefix = f"docker exec -w {folder} {name}"
    print(f"container: {name}")
    print(f"exec prefix: {prefix}")
    if os_name == "linux":
        print(f"Git Bash exec prefix: MSYS_NO_PATHCONV=1 {prefix}")
    print(f'example: {prefix} {shell} "uv --version"')
    report = " --report <filled-report.md>" if usage else ""
    stop_label = "overseer stop" if usage else "stop"
    print(f"{stop_label}: python tests/playground/play.py stop {name}{report}")


def slot_names(os_name: str) -> list[str]:
    return [f"legion-play-{os_name}-{slot}" for slot in range(1, CONTAINER_LIMIT[os_name] + 1)]


@contextmanager
def docker_output(*args: str, logs: bool = False) -> Iterator[IO[bytes]]:
    stderr = subprocess.STDOUT if logs else subprocess.DEVNULL
    with subprocess.Popen(["docker", *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=stderr) as process:  # noqa: S603, S607
        assert process.stdout is not None
        try:
            yield process.stdout
            # A tar reader can reach its end marker before Docker finishes writing padding.
            while process.stdout.read(65536):
                pass
            if process.wait() != 0:
                raise OSError("Docker could not read a scan source")
        finally:
            if process.poll() is None:
                process.kill()


def codex_tokens(content: bytes) -> list[bytes]:
    auth = json.loads(content)
    tokens = auth["tokens"]
    values = [tokens[key] for key in ("access_token", "refresh_token", "id_token")]
    if any(not isinstance(value, str) or not value.strip() for value in values) or auth.get("OPENAI_API_KEY"):
        raise ValueError("expected a Codex device login")
    return [value.encode() for value in values]


def codex_auth_copies(overseer: str) -> set[str]:
    accounts = ("member-a", "overseer-a") if overseer == "codex" else ("member-a",)
    return {f"{AGENTS}/{account}/auth.json" for account in accounts}


def report_leaks(entries: Iterable[tuple[str, bytes]], secrets: dict[str, list[bytes]], *, overseer: str = "claude") -> bool:
    leaked = False
    reported = set()
    auth_copies = codex_auth_copies(overseer)
    for location, content in entries:
        path = location.encode(errors="replace")
        for secret, values in secrets.items():
            place = (location, secret)
            if place in reported:
                continue
            scan_content = location not in auth_copies or secret != CODEX_LOGIN
            if any(value in path or (scan_content and value in content) for value in values):
                visible = path
                for other_values in secrets.values():
                    for value in other_values:
                        visible = visible.replace(value, b"[redacted]")
                print(f"leak: {visible.decode(errors='replace').encode('unicode_escape').decode()} ({secret})")
                reported.add(place)
                leaked = True
    return leaked


def file_chunks(location: str, stream: IO[bytes], overlap: int, size: int | None = None) -> Iterator[tuple[str, bytes]]:
    tail = b""
    yield location, b""
    while size is None or size > 0:
        data = stream.read(65536 if size is None else min(size, 65536))
        if not data:
            if size:
                raise OSError("Truncated Git object")
            break
        if size is not None:
            size -= len(data)
        chunk = tail + data
        yield location, chunk
        tail = chunk[-overlap:] if overlap else b""


def git_object_chunks(git_dir: Path, location: str, overlap: int) -> Iterator[tuple[str, bytes]]:
    # Git reads only the staged object store and a generated config. Ignore host Git configuration.
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    git = [shutil.which("git") or "git", "--git-dir", str(git_dir)]
    for pack in (git_dir / "objects/pack").glob("*.pack"):
        subprocess.run([*git, "index-pack", str(pack)], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)  # noqa: S603
    with subprocess.Popen([*git, "cat-file", "--batch-all-objects", "--batch"], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:  # noqa: S603
        assert process.stdout is not None
        try:
            while header := process.stdout.readline():
                oid, _, size = header.split()
                yield from file_chunks(f"{location} ({oid.decode('ascii')})", process.stdout, overlap, int(size))
                if process.stdout.read(1) != b"\n":
                    raise OSError("Invalid Git object delimiter")
            if process.wait() != 0:
                raise OSError("Git could not read the object store")
        finally:
            if process.poll() is None:
                process.kill()


def filesystem_chunks(output: IO[bytes], scratch: Path, overlap: int) -> Iterator[tuple[str, bytes]]:
    stores: dict[tuple[str, int], Path] = {}
    with tarfile.open(fileobj=output, mode="r|*") as archive:
        for member in archive:
            location = "/" + member.name.removeprefix("./").lstrip("/")
            if match := GIT_OBJECT.fullmatch(location):
                store, relative = match.groups()
                length = len(relative.removeprefix("pack/pack-").removesuffix(".pack").replace("/", ""))
                if not member.isfile() or length not in (40, 64):
                    raise OSError("Invalid Git object file")
                git_dir = stores.setdefault((store, length), scratch / str(len(stores)))
                target = git_dir / "objects" / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                data = archive.extractfile(member)
                assert data is not None
                with target.open("xb") as saved:
                    shutil.copyfileobj(data, saved)
                with target.open("rb") as saved:
                    yield from file_chunks(location, saved, overlap)
            elif location.startswith(("/home/owner/", "/work/", "/tmp/")):  # noqa: S108
                if member.isfile():
                    data = archive.extractfile(member)
                    assert data is not None
                    yield from file_chunks(location, data, overlap)
                else:
                    yield location, member.linkname.encode(errors="replace")
    for (store, length), git_dir in stores.items():
        (git_dir / "refs").mkdir()
        (git_dir / "HEAD").write_text("ref: refs/heads/scan\n", encoding="ascii")
        if length == 64:
            (git_dir / "config").write_text("[core]\nrepositoryFormatVersion = 1\n[extensions]\nobjectFormat = sha256\n", encoding="ascii")
        yield from git_object_chunks(git_dir, store, overlap)


def scan_usage(name: str, info: dict, report: IO[bytes]) -> str:
    try:
        labels = info["Config"]["Labels"]
        overseer = labels.get(OVERSEER_LABEL, "claude")
        check_mounts(info, overseer)
        credentials = read_credentials(usage_sources(overseer))
        if any(labels.get(CREDENTIAL_LABEL + secret) != credential.fingerprint for secret, credential in credentials.items()):
            return "safety: failed (credential source changed or fingerprint missing)"
        codex = set(codex_tokens(credentials[CODEX_LOGIN].content))
        auth_snapshots = {path.removeprefix(AGENTS.rsplit("/", 1)[0] + "/") for path in codex_auth_copies(overseer)}
        with docker_output("cp", f"{name}:{AGENTS}", "-") as output, tarfile.open(fileobj=output, mode="r|*") as archive:
            for member in archive:
                if member.name.removeprefix("./") in auth_snapshots:
                    if not member.isfile():
                        raise ValueError("invalid Codex auth snapshot")
                    auth = archive.extractfile(member)
                    assert auth is not None
                    codex.update(codex_tokens(auth.read()))
        secrets = {CODEX_LOGIN: list(codex)}
        if "claude-token" in credentials:
            secrets["claude-token"] = [parse_claude_token(credentials["claude-token"].content)]
        overlap = max(len(value) for values in secrets.values() for value in values) - 1
        metadata = json.dumps({key: info["Config"].get(key) for key in ("Env", "Labels")}, ensure_ascii=False).encode()
        leaked = report_leaks([("docker inspect (environment and labels)", metadata)], secrets)
        with docker_output("logs", name, logs=True) as output:
            leaked |= report_leaks(file_chunks("docker logs", output, overlap), secrets)
        leaked |= report_leaks(file_chunks(str(report.name), report, overlap), secrets)
        with tempfile.TemporaryDirectory() as scratch, docker_output("export", name) as output:
            leaked |= report_leaks(filesystem_chunks(output, Path(scratch), overlap), secrets, overseer=overseer)
    except (OSError, KeyError, TypeError, ValueError, tarfile.TarError, subprocess.SubprocessError, SystemExit):
        return "safety: failed (a scan source could not be read)"
    return "safety: failed (credential leak detected)" if leaked else "safety: ok"


@contextmanager
def scan_heartbeat() -> Iterator[None]:
    finished = threading.Event()

    def beat() -> None:
        while not finished.wait(SCAN_HEARTBEAT_SECONDS):
            print("stop: scanning usage evidence", flush=True)

    thread = threading.Thread(target=beat, daemon=True)
    thread.start()
    try:
        yield
    finally:
        finished.set()
        thread.join()


def stop(name: str, switch: bool, *, report: Path | None = None, force: bool = False) -> None:
    os_name = next((os_name for os_name in OS_NAMES if name in slot_names(os_name)), None)
    if os_name is None:
        raise SystemExit(f"'{name}' is not a playground container name.")
    ensure_mode(os_name, switch)
    info = inspect_container(name)
    if (info["Config"].get("Labels") or {}).get(USAGE_LABEL) == "1" and not force:
        if report is None:
            raise SystemExit("Supply --report <filled-report.md> for the usage leak scan, or --force to discard the container.")
        was_running = info["State"]["Running"]
        if was_running:
            docker("stop", "--time", "0", name)
            info = inspect_container(name)
        try:
            with report.open("r+b") as stream:
                before = file_version(os.fstat(stream.fileno()))
                with scan_heartbeat():
                    result = scan_usage(name, info, stream)
                if before != file_version(report.stat()):
                    raise SystemExit("safety: failed (report changed during scan). Usage container kept stopped.")
                stream.seek(0, os.SEEK_END)
                stream.write(f"\n\n{result}\n".encode())
        except OSError:
            raise SystemExit("safety: failed (could not append to report). Usage container kept stopped.") from None
        print(result)
        if result != "safety: ok":
            raise SystemExit("Usage container kept stopped. Use stop --force to delete it after inspection.")
        docker("rm", name)
        if not was_running or info["State"].get("OOMKilled"):
            raise SystemExit(f"Usage failed: container exited before stop (watchdog or runtime failure). Deleted: {name}")
    else:
        docker("rm", "-f", name)
    print(f"deleted: {name}")


def codex_login(switch: bool) -> None:
    ensure_mode("linux", switch)
    folder = secrets_folder()
    auth = folder / "codex"
    if not owner_path_safe(auth / "auth.json", Path(auth.anchor)):
        raise SystemExit("The Codex login path must be free of links.")
    print(f"Claude setup-token file: {folder / 'claude-token'}", flush=True)
    if (auth / "auth.json").is_file():
        print("skip: dedicated Codex login (already present)")
        return
    name = free_slot("linux")
    build_image("linux")
    auth.mkdir(parents=True, exist_ok=True, mode=0o700)
    docker(
        "create",
        "--name",
        name,
        *RESOURCES,
        "--log-driver",
        "none",
        "-t",
        "--mount",
        bind(auth, "/run/codex-login", readonly=False),
        IMAGES["linux"],
        "sh",
        "-c",
        "umask 077; export CODEX_HOME=/run/codex-login; exec timeout 600 codex -c cli_auth_credentials_store=file login --device-auth",
    )
    try:
        result = subprocess.run(["docker", "start", "-a", name], stdin=subprocess.DEVNULL, check=False)  # noqa: S603, S607
        if result.returncode or not (auth / "auth.json").is_file():
            raise SystemExit("Codex device sign-in did not complete.")
    finally:
        docker("rm", "-f", name)
    print(f"Codex sign-in saved in {auth}")


def changed_paths(base: str) -> list[str]:
    git = shutil.which("git") or "git"
    result = subprocess.run([git, "diff", "--name-only", base], cwd=ROOT, capture_output=True, text=True, check=True)  # noqa: S603
    return result.stdout.splitlines()


def project_root() -> Path:
    # The main checkout owns the scratch login, including when invoked from a linked worktree.
    git = shutil.which("git") or "git"
    result = subprocess.run([git, "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=ROOT, capture_output=True, text=True, check=True)  # noqa: S603
    return Path(result.stdout.strip()).parent


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    start_parser = commands.add_parser("start")
    start_parser.add_argument("os", choices=OS_NAMES)
    start_parser.add_argument("--intent")
    start_parser.add_argument("--overseer", choices=OVERSEERS, help="usage-loop overseer (default: claude)")
    stop_parser = commands.add_parser("stop")
    stop_parser.add_argument("name")
    stop_parser.add_argument("--report", type=Path)
    stop_parser.add_argument("--force", action="store_true")
    login_parser = commands.add_parser("codex-login")
    for sub in (start_parser, stop_parser, login_parser):
        sub.add_argument("--switch", action="store_true", help="switch Docker Desktop to the needed mode")
    commands.add_parser("select").add_argument("--base", required=True)
    args = parser.parse_args()
    if args.command == "start":
        start(args.os, args.switch, args.intent, args.overseer)
    elif args.command == "stop":
        stop(args.name, args.switch, report=args.report, force=args.force)
    elif args.command == "codex-login":
        codex_login(args.switch)
    else:
        for intent in select(changed_paths(args.base), HERE / "intents"):
            print(f"{intent.name}\tos={intent.os}\tbudget={intent.budget}m\t{HERE / 'intents' / (intent.name + '.md')}")


if __name__ == "__main__":
    main()
