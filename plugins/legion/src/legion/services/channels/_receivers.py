import sys
from collections import deque
from collections.abc import Callable
from pathlib import Path

from legion.services.channels import _bridge, _channel

RESTART_DELAY = 5
RESTART_WINDOW = 600
MAX_RESTARTS = 5
RECEIVER_START_TIMEOUT = 60
RECEIVER_EXIT_GRACE = 3
POLL_INTERVAL = 0.2
STOP_REASONS = {
    _bridge.CONFLICT: "another receiver is polling this bot",
    _bridge.UNAUTHORIZED: "the bot token was rejected",
}


# Run the initial bridge cycle, then retry crashes while its registration lives. After the last attempt it warns on the
# console and calls on_warning once. A permanent provider failure warns without retrying.
def supervise_bridge(
    start: Callable[[], int],
    registration_live: Callable[[], bool],
    stop: Callable[[], bool],
    *,
    wait: Callable[[float], bool],
    clock: Callable[[], float],
    on_warning: Callable[[], None],
) -> None:
    restarts: deque[float] = deque()
    while True:
        code = start()
        if code in {_bridge.STOPPED, _bridge.REFUSED} or stop() or not registration_live():
            return
        if reason := STOP_REASONS.get(code):
            print(f"telegram: {reason}; close and reopen this session", file=sys.stderr)
            on_warning()
            return
        if wait(RESTART_DELAY):
            return
        now = clock()
        while restarts and now - restarts[0] >= RESTART_WINDOW:
            restarts.popleft()
        if not registration_live() or stop():
            return
        if len(restarts) == MAX_RESTARTS:
            print(f"telegram: the bridge stopped {len(restarts) + 1} times in 10 minutes; close and reopen this session", file=sys.stderr)
            on_warning()
            return
        restarts.append(now)


# The caller supplies the channel name and prints its warning if the receiver fails.
def watch_receiver(
    pid_file: Path,
    stop: Callable[[], bool],
    *,
    wait: Callable[[float], bool],
    clock: Callable[[], float],
    home: Path,
) -> bool:
    deadline = clock() + RECEIVER_START_TIMEOUT
    while not stop():
        if identity := _channel.read_receiver(pid_file, home):
            break
        remaining = deadline - clock()
        if remaining <= 0:
            return not stop()
        if wait(min(POLL_INTERVAL, remaining)):
            return False
    else:
        return False

    while not stop():
        if _channel.receiver_identity(identity[0]) != identity:
            return not wait(RECEIVER_EXIT_GRACE) and not stop()
        if wait(POLL_INTERVAL):
            break
    return False
