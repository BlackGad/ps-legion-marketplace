# Dispatch: the journal and `legion wait`; admission and the runner live beside them.
from legion.services.dispatch._journal import (
    DispatchError,
    active_for_launch,
    read_dispatches,
    record_update_stop,
)
from legion.services.dispatch._wait import WaitResult, wait

__all__ = ["DispatchError", "WaitResult", "active_for_launch", "read_dispatches", "record_update_stop", "wait"]
