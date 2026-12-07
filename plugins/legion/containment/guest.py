# Run the shared supervisor in the image under the member UID.

import os
import re
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "plugin" / "src"))
from legion.core._attachment_inbox import INBOX
from legion.core._exchange_archive import INPUT_BRIEF, INPUT_LAUNCH, INPUT_PACK, git, unpack_input
from legion.core._home import owner_path_safe
from legion.core._skill_limits import load_limits
from legion.services.runs._named_run import Launch, MemberCommand, NamedRun, RunRefusalError, stage_checkout

_INPUTS = {INPUT_BRIEF, INPUT_LAUNCH, INPUT_PACK, INBOX}
_TOOLS = {"claude": "/usr/local/bin/claude", "codex": "/usr/local/bin/codex"}


def stage(root: Path) -> None:
    # Root owns the sticky directory and its inputs. The member can create its own files inside it.
    root.mkdir(0o700)
    unpack_input(root, sys.stdin.buffer, launch=True)
    root.chmod(0o1777)


def checkout(root: Path, commit: str, name: str, email: str) -> None:
    stage_checkout(root, commit)
    git(root / "repo", "config", "user.name", name)
    git(root / "repo", "config", "user.email", email)


def member(root: Path, tool: str, launch: Launch) -> MemberCommand:
    account_variable = "CLAUDE_CONFIG_DIR" if tool == "claude" else "CODEX_HOME"
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": "/home/member",
        "LEGION_ROLE": "member",
        "LEGION_PRIVATE_CHECKOUT": "1",
        "LEGION_TASK": str(root / INPUT_BRIEF),
        "LEGION_HOME": "/home/member",
        "UV_PROJECT_ENVIRONMENT": "/home/member/.legion-venv",
        "TZ": "UTC",
        account_variable: "/member/account",
        "DISABLE_AUTOUPDATER": "1",
        "DISABLE_TELEMETRY": "1",
    }
    if (root / INBOX).is_dir():
        env["LEGION_INBOX"] = str(root / INBOX)
    return MemberCommand(tool, [_TOOLS[tool], *launch.args], env)


def discard(root: Path) -> None:
    # Docker has already stopped all run writers. Each UID removes the entries it owns.
    if not root.exists():
        return
    if os.getuid() == 0:
        inbox = root / INBOX
        if not inbox.is_symlink() and inbox.is_dir() and inbox.stat().st_uid == 0:
            inbox.chmod(0o700)
            shutil.rmtree(inbox)
        for name in _INPUTS - {INBOX}:
            (root / name).unlink(missing_ok=True)
        root.rmdir()
    else:
        for path in root.iterdir():
            info = path.lstat()
            if path.name in _INPUTS and info.st_uid == 0:
                continue
            if stat.S_ISDIR(info.st_mode):
                shutil.rmtree(path)
            else:
                path.unlink()


def probe(deadline: str, program: str) -> None:
    # Docker may lose its client before the exec exits. Bound the tool in the container too.
    seconds = min(5, float(deadline) - time.time())
    if seconds < 0.001:
        raise SystemExit(124)
    tool = next(tool for tool, command in _TOOLS.items() if program == command)
    load_limits(tool).probe_guest(program, seconds)


def main() -> None:
    if sys.argv[1:] == ["check"]:
        return
    action, token, *args = sys.argv[1:]
    if not re.fullmatch(r"[0-9a-f]{32}", token):
        raise ValueError("invalid Contained run token")
    boundary = Path("/work/runs")
    root = boundary / token
    if not owner_path_safe(root, boundary):
        raise ValueError("the Contained run path contains a link")
    run = NamedRun(root, within=boundary)
    if action == "stage":
        stage(root)
    elif action == "checkout":
        checkout(root, *args)
    elif action == "start":
        (tool,) = args
        run.start(lambda: ([sys.executable, "-I", "-B", __file__, "supervise", token, tool], os.environ.copy()))
    elif action == "supervise":
        (tool,) = args
        run.supervise(lambda launch: member(root, tool, launch))
    elif action == "state":
        print(run.state())
    elif action == "stop":
        print(run.stop())
    elif action == "result":
        run.result(sys.stdout.buffer)
    elif action == "progress":
        run.progress(sys.stdout.buffer)
    elif action == "discard":
        discard(root)
    elif action == "probe":
        probe(*args)
    else:
        raise ValueError("unknown Contained run command")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RunRefusalError, ValueError, subprocess.CalledProcessError) as error:
        raise SystemExit(str(error)) from None
