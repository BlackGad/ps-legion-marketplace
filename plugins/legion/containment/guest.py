# The stock helper for the Contained exchange inside the Linux image.

import ctypes
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path

# The image stages Legion's source here. The shared format module uses only the standard library.
sys.path.insert(0, str(Path(__file__).resolve().parent / "plugin" / "src"))
from legion.core._attachment_inbox import INBOX
from legion.core._exchange_archive import (
    INPUT_BRIEF,
    INPUT_PACK,
    RESULT_BUNDLE,
    RESULT_LIMITS,
    RESULT_REPORTS,
    build_repository,
    git,
    unpack_input,
    write_output_archive,
)

OUTPUT_LIMITS = {name: RESULT_LIMITS[name] for name in (*RESULT_REPORTS, RESULT_BUNDLE)}


def stage(root: Path) -> None:
    # Root owns the staged inputs. The sticky run directory lets the member create repo and out.
    root.mkdir(0o700)
    try:
        unpack_input(root, sys.stdin.buffer)
    except ValueError as error:
        raise SystemExit(str(error)) from None
    root.chmod(0o1777)


def member(root: Path, commit: str, name: str, email: str, tool: str, *args: str) -> int:
    if not (root / INBOX).is_dir():
        os.environ.pop("LEGION_INBOX", None)
    build_repository(root, commit)
    repo = root / "repo"
    (root / "out").mkdir()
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
    write_output_archive(root / "out", sys.stdout.buffer, {name: OUTPUT_LIMITS[name] for name in names})


def cleanup(root: Path) -> None:
    owner = root.stat().st_uid
    for path in root.iterdir():
        if path.name in {INPUT_BRIEF, INPUT_PACK}:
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
    (root / INPUT_BRIEF).unlink()
    (root / INPUT_PACK).unlink()
    root.rmdir()


def probe(deadline: str, tool: str, *args: str) -> None:
    # Docker may lose its client before the exec exits. Bound the tool in the container too.
    seconds = min(5, float(deadline) - time.time())
    if seconds < 0.001:
        raise SystemExit(124)
    if tool == "/usr/local/bin/claude":
        reader = Path(__file__).with_name("plugin") / "src/legion/services/limits/limit_probes/_claude_http.py"
        os.execv(sys.executable, [sys.executable, "-I", str(reader), f"{seconds:.6f}"])  # noqa: S606 - The image supplies this fixed reader.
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
