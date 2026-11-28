#!/usr/bin/env python3
"""Record the playground's lease and member dispatch without logging raw arguments."""

import os
import subprocess
import sys
from pathlib import Path

LEGION = str(Path.home() / ".local/bin/legion")
STATES = {"free", "held", "stale", "foreign"}
MEMBER_FLAGS = {"--", "exec", "--dangerously-bypass-approvals-and-sandbox", "--json", "-"}
LAST_RESPONSE = ".legion/temp/task-slugify.report.md.last.md"


def options(args: list[str]) -> dict[str, str]:
    values = {}
    words = iter(args)
    for word in words:
        if word == "--":
            break
        flag, equals, value = word.partition("=")
        if flag in {"--repo", "--account", "--tool", "--process-id"}:
            values[flag] = value if equals else next(words, "")
    return values


def state(repo: Path) -> str:
    result = subprocess.run([LEGION, "lease", "status", "--repo", str(repo)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False)  # noqa: S603
    value = result.stdout.strip().decode("ascii", errors="replace")
    return value if result.returncode == 0 and value in STATES else "unknown"


def record(before: str, after: str, command: list[str]) -> None:
    with Path(os.environ["USAGE_LEASE_LOG"]).open("a", encoding="utf-8") as log:
        log.write(f"{before} -> {after} | {' '.join(command)}\n")


def member_command(args: list[str], demo: Path) -> list[str]:
    command = ["legion", "run", "--account", "member-a"]
    words = iter(args)
    for word in words:
        if word in MEMBER_FLAGS:
            command.append(word)
        elif word == "-C" and next(words, "") == str(demo):
            command += ["-C", "/work/demo"]
        elif word == "-o" and next(words, "") in {LAST_RESPONSE, str(demo / LAST_RESPONSE)}:
            command += ["-o", LAST_RESPONSE]
        else:
            command.append("[redacted]")
            break
    return command


def main(args: list[str]) -> None:
    # The global --home can precede either verb. Its value is never logged.
    words = args
    if words[:1] == ["--home"]:
        words = words[2:]
    elif words and words[0].startswith("--home="):
        words = words[1:]

    demo = Path(os.environ["USAGE_DEMO"]).resolve()
    if words[:1] == ["lease"] and len(words) >= 2 and words[1] in {"take", "status", "release"}:
        verb = words[1]
        flags = options(words[2:])
        if Path(flags.get("--repo", ".")).resolve() == demo:
            command = ["legion", "lease", verb, "--repo", "/work/demo"]
            if verb == "take":
                if (tool := flags.get("--tool")) is not None:
                    command += ["--tool", tool if tool in {"claude", "codex"} else "[redacted]"]
                if (account := flags.get("--account")) is not None:
                    command += ["--account", account if account == "overseer-a" else "[redacted]"]
            before = state(demo)
            result = subprocess.run([LEGION, *args], check=False)  # noqa: S603
            after = state(demo)
            record(before, after if result.returncode == 0 else "unknown", command)
            raise SystemExit(result.returncode)

    if words[:3] == ["run", "--account", "member-a"] or words[:2] == ["run", "--account=member-a"]:
        remaining = words[3:] if words[1] == "--account" else words[2:]
        # Keep Legion as the dispatch process, with the original stdin and signals.
        record(state(demo), "-", member_command(remaining, demo))

    os.execv(LEGION, [LEGION, *args])  # noqa: S606


if __name__ == "__main__":
    main(sys.argv[1:])
