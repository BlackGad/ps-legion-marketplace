# Run the shared supervisor in the image under the member UID.

import os
import shutil
import stat
import subprocess
import sys
import time
from contextlib import nullcontext
from functools import partial
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "plugin" / "src"))
from legion.core._attachment_inbox import INBOX
from legion.core._exchange_archive import INPUT_BRIEF, INPUT_LAUNCH, INPUT_PACK
from legion.core._home import owner_path_safe
from legion.core._skill_limits import load_limits
from legion.services.runs._entry import RunContext, RunRefusalError, run_entry, run_layout, supervise
from legion.services.runs._named_run import Launch, MemberCommand, NamedRun

_INPUTS = {INPUT_BRIEF, INPUT_LAUNCH, INPUT_PACK, INBOX}
_TOOLS = {"claude": "/usr/local/bin/claude", "codex": "/usr/local/bin/codex"}
_MEMBER_UID = 1000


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
    tool = next((tool for tool, command in _TOOLS.items() if program == command), None)
    if tool is None:
        raise RunRefusalError("unsupported Contained tool")
    load_limits(tool).probe_guest(program, seconds)


def main(base: Path = Path("/work/runs")) -> None:
    if sys.argv[1:] == ["check"]:
        return
    action, token, *args = sys.argv[1:]
    if action == "stage-inputs":
        allowed_uids = (0,)
    elif action == "discard":
        allowed_uids = (0, _MEMBER_UID)
    else:
        allowed_uids = (_MEMBER_UID,)
    if os.getuid() not in allowed_uids:
        raise RunRefusalError("wrong UID for Contained run command")
    # The image owns /work. Include /work/runs in the lexical link check.
    within = base.parent
    root = Path(run_layout(base, token).directory)
    if action in {"discard", "probe"} and not owner_path_safe(root, within):
        raise RunRefusalError("run path contains a link")

    if action in {"start", "supervise"}:
        (tool,) = args
        if tool not in _TOOLS:
            raise RunRefusalError("unsupported Contained tool")
    context = RunContext(
        base,
        within,
        lambda token, tool: ([sys.executable, "-I", "-B", __file__, "supervise", token, tool], os.environ.copy()),
        lambda directory, tool: nullcontext(partial(member, directory, tool)),
    )
    match (action, args):
        case ("stage-inputs", []):
            NamedRun(root, within=within).stage_inputs(sys.stdin.buffer)
            # Let the member create entries while the root-owned inputs stay protected.
            root.chmod(0o1777)
        case ("checkout", [commit]):
            NamedRun(root, within=within).checkout(commit)
        case ("supervise", [tool]):
            supervise(context, token, tool)
        case ("discard", []):
            discard(root)
        case ("probe", [deadline, program]):
            probe(deadline, program)
        case ("start" | "state" | "stop" | "result" | "progress", _):
            run_entry(context, action, token, tuple(args), sys.stdin.buffer, sys.stdout.buffer)
        case _:
            raise RunRefusalError("invalid Contained run command or operands")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RunRefusalError, ValueError, subprocess.CalledProcessError) as error:
        raise SystemExit(str(error)) from None
