from typing import Literal

from legion.services.dispatch._journal import Dispatch, runner_gone
from legion.services.dispatch._wait import expected_end

RunState = Literal["starting", "running", "overdue", "not_started", "no_watcher", "done", "failed", "stopped", "lost"]
UNDER_WORK: tuple[RunState, ...] = ("starting", "running", "overdue")


# What a run is at this moment. It reads the watching process and leaves the journal as it is.
def run_state(run: Dispatch, now: float) -> RunState:
    match run.state:
        case "done" | "failed" | "stopped" | "lost":
            return run.state
        case "starting" if now > run.claim_by:
            return "not_started"
        case "running" if runner_gone(run.runner_pid, run.runner_started):
            return "no_watcher"
        case "starting" | "running":
            end = expected_end(run.started_at or run.requested_at, run.expected_minutes)
            return "overdue" if end is not None and now > end else run.state
    raise ValueError(f"unknown state {run.state}")
