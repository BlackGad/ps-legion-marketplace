# While the overseer works, the Claude account it runs on is checked: a reading older than an hour is refreshed
# by a detached ping (at most one an hour), and a fresh low reading becomes one warning per window.
# Standard library only, like the rest of the hook.

import json
import shutil
import subprocess
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Optional

from legion.core._home import settings_path
from legion.core._lease_record import LeaseUnreadableError, read_lease
from legion.services.accounts._reading_files import reading_path

MAX_AGE = 3600
LOW_LEFT = 20
WINDOW_HOURS = {"five_hour": 5, "seven_day": 24 * 7}


def watch_limits(repo: Path, home: Path, environment: Mapping[str, str], now: float, spawn: Callable[[list[str]], None] | None = None) -> str:
    if environment.get("LEGION_ROLE", "").lower() == "member":
        return ""
    account = overseer_account(repo, home)
    if account is None:
        return ""
    state_file = reading_path(home, account).with_suffix(".watch.json")
    state = read_json(state_file)
    reading = read_json(reading_path(home, account))
    observed_at = reading.get("observed_at")
    if not isinstance(observed_at, (int, float)) or now - observed_at > MAX_AGE:
        ping_if_due(account, state, state_file, environment, now, spawn or detached)
        return ""
    warned = state.get("warned")
    warned = warned if isinstance(warned, list) else []
    messages = []
    for row in reading.get("rows", []):
        key, message = low_window(account, row, observed_at, now)
        if message and key not in warned:
            warned.append(key)
            messages.append(message)
    if messages:
        state["warned"] = warned[-20:]
        write_json(state_file, state)
    return "\n".join(messages)


# The lease names the overseer; only a Claude subscription account has readings to watch.
def overseer_account(repo: Path, home: Path) -> Optional[str]:
    try:
        lease = read_lease(repo)
    except LeaseUnreadableError:
        return None
    if lease is None or lease.tool != "claude":
        return None
    agents = read_json(settings_path(home)).get("agents")
    for agent in agents if isinstance(agents, list) else []:
        if isinstance(agent, dict) and agent.get("id") == lease.account and agent.get("tool") == "claude" and not agent.get("provider"):
            return lease.account
    return None


def ping_if_due(account: str, state: dict, state_file: Path, environment: Mapping[str, str], now: float, spawn: Callable[[list[str]], None]) -> None:
    last = state.get("pinged_at")
    if isinstance(last, (int, float)) and now - last < MAX_AGE:
        return
    program = shutil.which("legion")
    if program is None:
        return
    home = environment.get("LEGION_HOME")
    spawn([program, *(["--home", home] if home else []), "limits", "--id", account, "--ping"])
    state["pinged_at"] = now
    write_json(state_file, state)


def detached(command: list[str]) -> None:
    subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


# Returns the once-per-window key and the warning, or an empty message while the window is fine.
def low_window(account: str, row: object, observed_at: float, now: float) -> tuple[str, str]:
    if not isinstance(row, dict):
        return "", ""
    window, used, resets = row.get("window"), row.get("used"), row.get("resets")
    if not (isinstance(window, str) and isinstance(used, str) and isinstance(resets, str)) or not used.endswith("%"):
        return "", ""
    try:
        left = 100 - int(used.removesuffix("%"))
    except ValueError:
        return "", ""
    reset_at = reset_time(resets)
    if reset_at is not None and reset_at <= now:
        return "", ""  # The window has reset; the reading no longer describes it.
    hours_left = None if reset_at is None else (reset_at - observed_at) / 3600
    if left < LOW_LEFT or runs_out_within_hour(window, left, hours_left):
        until = f"resets {resets}" if reset_at is not None else "reset time unknown"
        message = f"legion limits: the overseer's account {account} has {max(0, left)}% left in its {window} window ({until}). Tell the owner now on the console and every connected channel."
        return f"{window}|{resets}", message
    return "", ""


# The pace so far (used percent over the elapsed part of the window) would use up the rest within an hour,
# and before the window resets.
def runs_out_within_hour(window: str, left: int, hours_to_reset: float | None) -> bool:
    length = WINDOW_HOURS.get(window)
    if length is None or hours_to_reset is None:
        return False
    elapsed = length - hours_to_reset
    if elapsed <= 0 or left >= 100:
        return False
    hours_to_empty = left / ((100 - left) / elapsed)
    return hours_to_empty < 1 and hours_to_empty < hours_to_reset


def reset_time(text: str) -> float | None:
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M").astimezone().timestamp()
    except ValueError:
        return None


def read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_json(path: Path, data: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")
    except OSError:
        pass  # A warning lost to a full disk is better than a failed tool call.
