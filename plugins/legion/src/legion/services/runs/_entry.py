# Shared destination entry. Each pipe supplies its own launcher and member scope.

import re
from collections.abc import Callable
from contextlib import AbstractContextManager, ExitStack
from dataclasses import dataclass
from pathlib import Path, PurePath
from typing import IO

from legion.core._attachment_inbox import INBOX
from legion.core._exchange_archive import INPUT_BRIEF, RESULT_REPORTS, VERBS
from legion.services.runs._named_run import (
    Launch,
    MemberCommand,
    NamedRun,
    RunRefusalError,
)

__all__ = ["RunContext", "RunLayout", "RunRefusalError", "run_entry", "run_layout", "supervise"]

_ARITY = {verb: len(fields) - 3 for verb, fields in VERBS if "token" in fields}


@dataclass(frozen=True)
class RunLayout:
    directory: PurePath
    repo: PurePath
    brief: PurePath
    inbox: PurePath
    out: PurePath
    report: PurePath


def run_layout(base: PurePath, token: str) -> RunLayout:
    if not re.fullmatch(r"[0-9a-f]{32}", token):
        raise RunRefusalError("invalid run token")
    directory = base / token
    out = directory / "out"
    return RunLayout(directory, directory / "repo", directory / INPUT_BRIEF, directory / INBOX, out, out / RESULT_REPORTS[0])


@dataclass(frozen=True)
class RunContext:
    base: Path
    within: Path
    supervisor_command: Callable[[str, str], tuple[list[str], dict[str, str]]]
    member_scope: Callable[[Path, str], AbstractContextManager[Callable[[Launch], MemberCommand]]]


def run_entry(context: RunContext, verb: str, token: str, operands: tuple[str, ...], source: IO[bytes], target: IO[bytes], *, configure: Callable[[Path], None] | None = None) -> None:
    if _ARITY.get(verb) != len(operands):
        raise RunRefusalError("invalid run verb or operands")
    run = NamedRun(Path(run_layout(context.base, token).directory), within=context.within)
    match verb:
        case "stage":
            run.stage(operands[0], source, configure=configure)
            target.write(b"staged\n")
        case "start":
            run.start(lambda: context.supervisor_command(token, operands[0]))
            target.write(b"started\n")
        case "state":
            target.write(f"{run.state()}\n".encode("ascii"))
        case "stop":
            target.write(f"{run.stop()}\n".encode("ascii"))
        case "progress":
            run.progress(target)
        case "result":
            run.result(target)
        case "discard":
            target.write(b"discarded\n" if run.discard() else b"skip: worker run (already done)\n")


def supervise(context: RunContext, token: str, principal: str) -> None:
    directory = Path(run_layout(context.base, token).directory)
    run = NamedRun(directory, within=context.within)
    with ExitStack() as scope:
        # NamedRun checks the path, stop marker and staged inputs before preparing a member.
        def prepare(launch: Launch) -> MemberCommand:
            return scope.enter_context(context.member_scope(directory, principal))(launch)

        run.supervise(prepare)
