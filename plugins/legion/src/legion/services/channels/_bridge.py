import os
import sys
import time
from collections.abc import Callable
from contextlib import suppress
from functools import partial
from pathlib import Path
from typing import Optional

import psutil
from filelock import FileLock
from legion.core._atomic_write import atomic_write_bytes
from legion.services.channels import _inbox
from legion.services.channels._telegram import (
    Access,
    Message,
    Post,
    TelegramError,
    Update,
    User,
    bot_folder,
    call_bot,
    parse_updates,
    read_token,
)

MAX_BACKOFF = 60


def process_alive(pid: int) -> bool:
    try:
        if pid <= 0 or not psutil.pid_exists(pid):
            return False
        process = psutil.Process(pid)
        return process.status() != psutil.STATUS_ZOMBIE and process.is_running()
    except (psutil.NoSuchProcess, OverflowError):
        return False
    except psutil.AccessDenied:
        # A PID we cannot inspect may still hold the bridge.
        return True


def _live_pid(path: Path, alive: Callable[[int], bool]) -> bool:
    try:
        return alive(int(path.read_text(encoding="utf-8").strip()))
    except (OSError, ValueError):
        return False


def _claim_pid_file(path: Path, alive: Callable[[int], bool]) -> bool:
    with FileLock(path.with_suffix(".lock")):
        if _live_pid(path, alive):
            return False
        atomic_write_bytes(path, str(os.getpid()).encode("ascii"), keep_mode=False)
        return True


def release_pid_file(path: Path, pid: int) -> None:
    with FileLock(path.with_suffix(".lock")), suppress(FileNotFoundError):
        if path.read_text(encoding="utf-8").strip() == str(pid):
            path.unlink()


def _allow_from(folder: Path) -> list[str]:
    try:
        access = Access.model_validate_json((folder / "access.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if access.dm_policy == "disabled":
        return []
    return access.allow_from


def _inbox_text(message: Message, sender: User) -> Optional[str]:
    text = message.text or message.caption
    if not text:
        return None
    name = " ".join(str(sender.username or sender.first_name or sender.id).split())
    return f"telegram chat_id={message.chat.id} message_id={message.message_id} user={name}\n{text}"


def _deliver_updates(updates: list[Update], allowed: list[str], repo: Path, deliver: Callable[[Path, str, str], None]) -> None:
    for item in updates:
        message = item.message
        if message is None or message.sender is None or message.chat.type != "private" or str(message.sender.id) not in allowed:
            continue
        text = _inbox_text(message, message.sender)
        if text:
            deliver(repo, "telegram", text)


def run(
    channel: str,
    repo: Path,
    *,
    post: Post = call_bot,
    alive: Callable[[int], bool] = process_alive,
    deliver: Optional[Callable[[Path, str, str], None]] = None,
    sleep: Callable[[float], None] = time.sleep,
    home: Optional[Path] = None,
) -> int:
    send = deliver or partial(_inbox.send, home=home)
    try:
        token = read_token(channel, home)
    except TelegramError as error:
        print(f"telegram: {error}", file=sys.stderr)
        return 1
    folder = bot_folder(channel, home)
    pid_file = folder / "bridge.pid"
    bot_pid = folder / "bot.pid"
    waiting = claimed = False
    offset: Optional[int] = None
    backoff = 1
    try:
        while _live_pid(bot_pid, alive) or not _claim_pid_file(pid_file, alive):
            if not waiting:
                print("telegram: waiting for the current poller to stop", file=sys.stderr)
                waiting = True
            sleep(1)
        claimed = True
        while True:
            fields = {"timeout": "30", "allowed_updates": '["message"]'}
            if offset is not None:
                fields["offset"] = str(offset)
            try:
                updates = parse_updates(post(token, "getUpdates", fields, []))
            except TelegramError as error:
                if error.code == 409:
                    print(f"telegram: another program is polling this bot ({error})", file=sys.stderr)
                    return 1
                if error.code == 401:
                    print(f"telegram: {error}", file=sys.stderr)
                    return 1
                sleep(backoff)
                backoff = min(backoff * 2, MAX_BACKOFF)
                continue
            backoff = 1
            _deliver_updates(updates, _allow_from(folder), repo, send)
            if updates:
                offset = updates[-1].update_id + 1
    except KeyboardInterrupt:
        return 0
    finally:
        if claimed:
            release_pid_file(pid_file, os.getpid())
