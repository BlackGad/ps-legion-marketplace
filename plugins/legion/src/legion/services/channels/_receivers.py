import os
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from contextlib import ExitStack, suppress
from pathlib import Path

import click
from filelock import FileLock

from legion.core import _home, _settings_io, _stop_event
from legion.core._atomic_write import atomic_write_bytes
from legion.core._launch_record import LAUNCH_ID, GuardianLaunch, read_guardian_launch
from legion.core._settings_models import Channel, ChannelDescriptor, PersonalisationSettings
from legion.services.channels import _channel, _telegram

STOPPED = 0
CONFLICT = 3
UNAUTHORIZED = 4
REFUSED = 5
WARNING_SECONDS = 5.0
RESTART_DELAY = 5
RESTART_WINDOW = 600
MAX_RESTARTS = 5
RECEIVER_START_TIMEOUT = 60
RECEIVER_EXIT_GRACE = 3
POLL_INTERVAL = 0.2
STOP_REASONS = {
    CONFLICT: "another receiver is polling this bot",
    UNAUTHORIZED: "the bot token was rejected",
    REFUSED: "the listener could not open or keep its channel",
}


def supervise_listener(
    start: Callable[[], int],
    registration_live: Callable[[], bool],
    stop: Callable[[], bool],
    *,
    wait: Callable[[float], bool],
    clock: Callable[[], float],
    on_warning: Callable[[str], None],
) -> None:
    restarts: deque[float] = deque()
    while True:
        code = start()
        if code == STOPPED or stop() or not registration_live():
            return
        if reason := STOP_REASONS.get(code):
            on_warning(reason)
            return
        if wait(RESTART_DELAY):
            return
        now = clock()
        while restarts and now - restarts[0] >= RESTART_WINDOW:
            restarts.popleft()
        if not registration_live() or stop():
            return
        if len(restarts) == MAX_RESTARTS:
            on_warning(f"the listener stopped {len(restarts) + 1} times in 10 minutes")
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
        current = _channel.receiver_identity(identity[0])
        if current is None or (identity[1] is not None and current[1] is not None and current != identity):
            return not wait(RECEIVER_EXIT_GRACE) and not stop()
        if current[1] is not None:
            identity = current
        if wait(POLL_INTERVAL):
            break
    return False


def check_receiver(folder: Path, descriptor: ChannelDescriptor, home: Path) -> str | None:
    for filename in descriptor.receiver_pid_files.values():
        path = folder / filename
        if identity := _channel.read_receiver(path, home, strict=True):
            return f"{path} names live process {identity[0]}. Close that receiver, or delete the file if none runs."
    return None


def claim_pid_file(pid_file: Path, paths: list[Path], home: Path, require_owner: Callable[[], object]) -> bool:
    lock = pid_file.with_suffix(".lock")
    if not _home.owner_path_safe(lock, home):
        raise _channel.ChannelError(_home.link_refusal(lock))
    with FileLock(lock):
        require_owner()
        receivers = [_channel.read_receiver(path, home, strict=True) for path in paths]
        if any(receivers):
            return False
        atomic_write_bytes(pid_file, str(os.getpid()).encode("ascii"), keep_mode=False)
        return True


def release_pid_file(path: Path, pid: int, home: Path) -> None:
    lock = path.with_suffix(".lock")
    if not _home.owner_path_safe(lock, home) or not _home.owner_path_safe(path, home) or not path.is_file():
        return
    with suppress(OSError, UnicodeError), FileLock(lock):
        if _home.owner_path_safe(path, home) and path.read_text(encoding="utf-8").strip() == str(pid):
            path.unlink()


def start_listener(launch: GuardianLaunch, home: Path, folders: dict[str, Path], environment: dict[str, str]) -> subprocess.Popen[bytes] | None:
    folder = folders.get("telegram")
    ref = _channel.channel_descriptor("telegram").tools.get(launch.tool)
    if folder is None or not ref or not ref.listener:
        return None
    python = sys.executable
    child_env = environment | {LAUNCH_ID: launch.launch_id}
    if sys.platform == "win32" and sys.prefix != sys.base_prefix:
        # Use CPython's virtual-environment lookup without the Windows redirector process.
        python = getattr(sys, "_base_executable", sys.executable)
        child_env["__PYVENV_LAUNCHER__"] = sys.executable
    command = [python, "-m", "legion.cli", "--home", str(home), "channel", "listen", "--channel", launch.channel, "--repo", str(launch.repo), "--launch", launch.launch_id]
    output_path, error_path = folder / "listener.log", folder / "listener.err"
    for path in (output_path, error_path):
        if not _home.owner_path_safe(path, home):
            raise _channel.ChannelError(_home.link_refusal(path))
    with output_path.open("ab") as output, error_path.open("ab") as error:
        # Inherit the tab's console so closing it also ends the listener, even without parent cleanup.
        if _stop_event.stop_raised(home, pid=os.getpid()):
            return None
        return subprocess.Popen(command, cwd=launch.repo, env=child_env, stdin=subprocess.DEVNULL, stdout=output, stderr=error)


def stop_listener(process: subprocess.Popen[bytes], pid_file: Path, home: Path) -> None:
    # The direct interpreter owns the PID claim. Kill only the process this launch started.
    try:
        process.kill()
        process.wait(timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        pass
    release_pid_file(pid_file, process.pid, home)


# The bound chat of this launch is the only place the warning goes. One short attempt; a failed send is one console line.
def warn_stopped(binding: Channel, home: Path, reason: str) -> None:
    click.echo(f"{binding.kind}: {reason}; close and reopen this session", err=True)
    if binding.kind != "telegram":
        return
    try:
        _telegram.send(
            binding.id,
            binding.target,
            f"Telegram stopped listening for this session: {reason}. Close and reopen it to hear you again.",
            "text",
            None,
            [],
            home=home,
            deadline=time.monotonic() + WARNING_SECONDS,
        )
    except _telegram.TelegramError as error:
        click.echo(" ".join(str(error).split()), err=True)


def _listener_worker(
    launch: GuardianLaunch,
    home: Path,
    folders: dict[str, Path],
    environment: dict[str, str],
    stop: threading.Event,
    cleanup: ExitStack,
    filename: str,
    stopping: Callable[[], bool],
    on_warning: Callable[[str], None],
) -> Callable[[], None] | None:
    receipt = read_guardian_launch(home, launch.launch_id)
    registration = _stop_event.registered_launcher(home, receipt) if receipt is not None else None
    if registration is None:
        return None
    # Start the first listener in the launch thread so startup errors reach the existing launcher error path.
    pending = start_listener(launch, home, folders, environment)
    if pending is None:
        return None
    pid_file = folders["telegram"] / filename

    def clean_pending() -> None:
        if pending is not None:
            stop_listener(pending, pid_file, home)

    def run_listener() -> int:
        nonlocal pending
        process, pending = pending, None
        if process is None:
            try:
                process = start_listener(launch, home, folders, environment)
            except (OSError, _channel.ChannelError) as error:
                click.echo(f"telegram: {' '.join(str(error).split())}", err=True)
                return REFUSED
            if process is None:
                return REFUSED
        try:
            while not stopping():
                if (code := process.poll()) is not None:
                    return code
                stop.wait(POLL_INTERVAL)
            return STOPPED
        finally:
            stop_listener(process, pid_file, home)

    def registration_live() -> bool:
        return receipt is not None and _stop_event.registered_launcher(home, receipt) == registration

    def supervise() -> None:
        supervise_listener(run_listener, registration_live, stopping, wait=stop.wait, clock=time.monotonic, on_warning=on_warning)

    cleanup.callback(clean_pending)
    return supervise


def start_receivers(launch: GuardianLaunch, home: Path, settings: PersonalisationSettings, channels: dict[str, str], folders: dict[str, Path], environment: dict[str, str], cleanup: ExitStack) -> None:
    if not launch.channel:
        return
    if launch.pairing is None and (telegram := channels.get("telegram")) is not None:
        click.echo("checking: telegram menu", err=True)
        try:
            click.echo(_telegram.menu(telegram, home))
        except (_telegram.TelegramError, _channel.ChannelError, OSError, RuntimeError) as error:
            reason = " ".join(str(error).split())
            click.echo(f"warning: Telegram menu for channel {telegram}: {reason}", err=True)
    kind, channel = launch.channel_kind, launch.channel
    folder = folders.get(kind)
    ref = _channel.channel_descriptor(kind).tools[launch.tool]
    if folder is None or not ref.receiver_pid_file:
        return
    binding = next(row for row in settings.channels if row.id == channel)
    stop = threading.Event()
    pid_file = folder / ref.receiver_pid_file

    def stopping() -> bool:
        return stop.is_set() or _stop_event.stop_raised(home, pid=os.getpid())

    def warn(reason: str) -> None:
        with suppress(_settings_io.SettingsError):
            if all(row.id != binding.id for row in _settings_io.load(home).channels):
                return
        warn_stopped(binding, home, reason)

    def watch() -> None:
        if watch_receiver(pid_file, stopping, wait=stop.wait, clock=time.monotonic, home=home) and not stopping():
            warn(f"receiver for channel {binding.id} stopped")

    worker = _listener_worker(launch, home, folders, environment, stop, cleanup, ref.receiver_pid_file, stopping, warn) if ref.listener else watch
    if worker is not None:
        thread = threading.Thread(target=worker)
        thread.start()
        cleanup.callback(thread.join)
        cleanup.callback(stop.set)
