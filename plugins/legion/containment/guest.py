# The stock helper for the Contained exchange inside the Linux image.

import ctypes
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import time
from contextlib import suppress
from pathlib import Path

# The image stages Legion's source here. The shared format module uses only the standard library.
sys.path.insert(0, str(Path(__file__).resolve().parent / "plugin" / "src"))
from legion.core._attachment_inbox import DELIVERY_FAILED, INBOX, portable_name

MIRROR = Path("/work/mirror.git")
MIRROR_REF = "refs/heads/admitted"
RESULT_BRANCH = "legion-result"
MAX_REPORT = 8 * 1024 * 1024
MAX_BUNDLE = 256 * 1024 * 1024


def git(folder: Path, *args: str) -> str:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null", GIT_ATTR_NOSYSTEM="1", GIT_ALLOW_PROTOCOL="file", GIT_NO_REPLACE_OBJECTS="1")
    command = ["git", "-C", str(folder), "-c", f"safe.directory={MIRROR}", "-c", "core.hooksPath=/dev/null", *args]
    return subprocess.run(command, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True, check=True).stdout.strip()  # noqa: S603 - Fixed Git executable and argument vector.


def unpack(root: Path) -> None:
    inbox = root / INBOX
    try:
        with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as incoming:
            seen = set()
            for entry in incoming:
                key = entry.name.lower()
                if entry.type not in (tarfile.REGTYPE, tarfile.AREGTYPE) or entry.sparse is not None or entry.size < 0 or key in seen:
                    raise ValueError(DELIVERY_FAILED)
                seen.add(key)
                if entry.name in ("brief.md", "input.bundle"):
                    path = root / entry.name
                else:
                    prefix, _, name = entry.name.partition("/")
                    if prefix != INBOX or not portable_name(name):
                        raise ValueError(DELIVERY_FAILED)
                    inbox.mkdir(0o700, exist_ok=True)
                    path = inbox / name
                source = incoming.extractfile(entry)
                assert source is not None
                with source, path.open("xb") as target:
                    shutil.copyfileobj(source, target)
                if path.parent == inbox:
                    path.chmod(0o444)
        if inbox.is_dir():
            inbox.chmod(0o555)
    except (OSError, ValueError, tarfile.TarError, OverflowError):
        raise SystemExit(DELIVERY_FAILED) from None


def stage(root: Path, commit: str) -> None:
    # Root owns the mirror, run directory, brief and inbox. The sticky run directory lets the member create repo and out.
    root.mkdir(0o700)
    unpack(root)
    brief = root / "brief.md"
    brief.chmod(0o444)
    bundle = root / "input.bundle"
    if bundle.is_file():
        if not MIRROR.exists():
            MIRROR.mkdir(0o755)
            git(MIRROR, "init", "--quiet", "--bare", "--template=", "--object-format=" + ("sha1" if len(commit) == 40 else "sha256"))
        advertised = git(MIRROR, "bundle", "list-heads", str(bundle)).split()
        if len(advertised) != 2 or advertised[0] != commit or not (advertised[1] == "HEAD" or advertised[1].startswith("refs/heads/")):
            raise ValueError("unexpected Contained input commit")
        git(MIRROR, "fetch", "--no-tags", "--no-auto-maintenance", str(bundle), f"+{advertised[1]}:{MIRROR_REF}")
        bundle.unlink()
    if git(MIRROR, "rev-parse", "--verify", MIRROR_REF) != commit:
        raise ValueError("the Contained mirror does not hold the admitted commit")
    root.chmod(0o1777)


def member(root: Path, commit: str, name: str, email: str, tool: str, *args: str) -> int:
    if not (root / INBOX).is_dir():
        os.environ.pop("LEGION_INBOX", None)
    repo = root / "repo"
    repo.mkdir()
    (root / "out").mkdir()
    git(repo, "init", "--quiet", "--template=", "--object-format=" + ("sha1" if len(commit) == 40 else "sha256"))
    git(repo, "fetch", "--no-tags", "--no-auto-maintenance", str(MIRROR), MIRROR_REF)
    git(repo, "switch", "--quiet", "-c", RESULT_BRANCH, commit)
    git(repo, "config", "user.name", name)
    git(repo, "config", "user.email", email)
    # Adopt even detached descendants so they cannot write to outputs after the tool exits.
    if ctypes.CDLL(None).prctl(36, 1, 0, 0, 0) != 0:  # PR_SET_CHILD_SUBREAPER
        raise OSError("could not supervise Contained member processes")
    code = subprocess.call([tool, *args], cwd=repo)  # noqa: S603 - The checked host launch plan supplies the tool and arguments.
    deadline = time.monotonic() + 5
    while True:
        try:
            if os.waitpid(-1, os.WNOHANG)[0]:
                continue
        except ChildProcessError:
            break
        if time.monotonic() >= deadline:
            raise OSError("Contained member processes did not exit")
        children = Path(f"/proc/self/task/{os.getpid()}/children").read_text(encoding="ascii").split()
        for pid in children:
            with suppress(ProcessLookupError):
                os.kill(int(pid), signal.SIGKILL)
        time.sleep(0.02)
    (root / ".exited").touch(exist_ok=False)
    return code if code >= 0 else 128 - code


def collect(root: Path, *names: str) -> None:
    if not (root / ".exited").is_file():
        raise OSError("the Contained member did not confirm exit")
    out = root / "out"
    if not stat.S_ISDIR(out.lstat().st_mode):
        raise OSError("the Contained output directory is not a directory")
    limits = {"report.md": MAX_REPORT, "report.md.last.md": MAX_REPORT, "result.bundle": MAX_BUNDLE}
    with tarfile.open(fileobj=sys.stdout.buffer, mode="w|") as archive:
        for name in names:
            try:
                fd = os.open(out / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            except FileNotFoundError:
                continue
            with os.fdopen(fd, "rb") as source:
                info = os.fstat(source.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limits[name]:
                    raise OSError("the Contained output is not a bounded regular file")
                entry = tarfile.TarInfo(name)
                entry.size = info.st_size
                archive.addfile(entry, source)


def cleanup(root: Path) -> None:
    owner = root.stat().st_uid
    for path in root.iterdir():
        if path.name == "brief.md":
            continue
        info = path.lstat()
        if stat.S_ISDIR(info.st_mode):
            if path.name != INBOX or info.st_uid != owner:
                shutil.rmtree(path)
        else:
            path.unlink()


def discard(root: Path) -> None:
    inbox = root / INBOX
    if not inbox.is_symlink() and inbox.is_dir():
        inbox.chmod(0o700)
        shutil.rmtree(inbox)
    (root / "brief.md").unlink()
    root.rmdir()


def probe(deadline: str, tool: str, *args: str) -> None:
    # Docker may lose its client before the exec exits. Bound the tool in the container too.
    seconds = min(5, float(deadline) - time.time())
    if seconds < 0.001:
        raise SystemExit(124)
    os.execv("/usr/bin/timeout", ["timeout", "--signal=KILL", f"{seconds:.6f}s", tool, *args])  # noqa: S606 - The verified runner supplies the stock tool and metadata arguments.


def main() -> None:
    action, token, *args = sys.argv[1:]
    if not re.fullmatch(r"[0-9a-f]{32}", token):
        raise ValueError("invalid Contained run token")
    root = Path("/work/runs") / token
    if action == "stage":
        stage(root, *args)
    elif action == "member":
        raise SystemExit(member(root, *args))
    elif action == "probe":
        probe(*args)
    elif action == "collect":
        collect(root, *args)
    elif action == "cleanup":
        cleanup(root)
    elif action == "discard":
        discard(root)
    else:
        raise ValueError("unknown Contained run command")


if __name__ == "__main__":
    main()
