import re
import time
from dataclasses import dataclass
from pathlib import Path

from legion.core._process import live_legion_waits
from legion.core._settings_models import NAME_PATTERN
from legion.services.dispatch._journal import (
    ACTIVE,
    TERMINAL,
    DispatchError,
    read_dispatches,
)

JOURNAL_BUSY_SECONDS = 0.25
TIMEOUT = "dispatch attention check timed out"
# Only an ID that looks like a dispatch ID goes into the reason; the journal is data, not a message.
DISPATCH_ID = re.compile(NAME_PATTERN)


@dataclass(frozen=True)
class Attention:
    wait: tuple[str, ...]
    collect: tuple[str, ...]
    error: str | None


# A Guardian hears about its own runs in every repository, and about every run in the given one.
def attention(home: Path, repo: Path, *, guardian: str = "", budget_seconds: float = 3.0) -> Attention:
    if budget_seconds <= 0:
        return Attention((), (), TIMEOUT)
    deadline = time.monotonic() + budget_seconds
    try:
        busy_seconds = min(JOURNAL_BUSY_SECONDS, budget_seconds)
        rows = read_dispatches(home, repo=repo, include_finished=True, busy_seconds=busy_seconds)
        if guardian:
            listed = {row.id for row in rows}
            rows += [row for row in read_dispatches(home, include_finished=True, busy_seconds=busy_seconds) if row.caller == guardian and row.id not in listed]
    except DispatchError as error:
        return Attention((), (), str(error))
    except Exception:
        return Attention((), (), "could not read the dispatch journal")
    active = tuple(row.id for row in rows if row.state in ACTIVE)
    collect = tuple(row.id for row in rows if row.state in TERMINAL)
    try:
        waiting = live_legion_waits(home, set(active), deadline=deadline) if active else set()
        if time.monotonic() >= deadline:
            raise TimeoutError
    except TimeoutError:
        return Attention((), (), TIMEOUT)
    except Exception:
        return Attention((), (), "could not inspect live wait processes")
    return Attention(tuple(id for id in active if id not in waiting), collect, None)


def attention_reason(found: Attention) -> str | None:
    if found.error:
        return None
    actions = []
    for verb, ids in (("wait on", found.wait), ("collect", found.collect)):
        if ids:
            named = [id for id in ids if len(id) <= 64 and DISPATCH_ID.fullmatch(id)]
            others = len(ids) - len(named)
            names = [*named, f"{others} other{'s' if others > 1 else ''}"] if others else named
            noun = "run" if len(ids) == 1 and not others else "runs"
            actions.append(f"{verb} {noun} {', '.join(names)}")
    if not actions:
        return None
    reason = " and ".join(actions)
    return reason[0].upper() + reason[1:] + "."
