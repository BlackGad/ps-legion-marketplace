# Host-side inputs shared by Contained and SSH dispatch.

import os
import subprocess
import sys
import tarfile
import time
from collections.abc import Mapping
from contextlib import suppress
from pathlib import Path
from typing import IO

import psutil

from legion.core import _process, _stop_event
from legion.core._attachment_inbox import DELIVERY_FAILED
from legion.core._exchange_archive import INPUT_PACK
from legion.core._run import _native_command, hidden_creation_flags
from legion.services.dispatch import _attachments, _contained_git
from legion.services.dispatch._journal import DispatchError


def pack_objects(target: _contained_git.Target, path: Path) -> None:
    revision_list, env = _contained_git.git_command(target.worktree, "rev-list", "--objects", "--no-object-names", "-n", "1", target.commit, isolated=True)
    pack_command, _ = _contained_git.git_command(target.worktree, "pack-objects", "--stdout", isolated=True)
    flags = hidden_creation_flags()
    failure = "could not pack the admitted commit"
    try:
        with (
            path.open("xb") as output,
            subprocess.Popen(revision_list, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=flags) as objects,
        ):
            assert objects.stdout is not None
            try:
                result = subprocess.run(pack_command, env=env, stdin=objects.stdout, stdout=output, stderr=subprocess.DEVNULL, creationflags=flags, timeout=900, check=False)
                objects.stdout.close()
                if result.returncode or objects.wait(timeout=5):
                    raise DispatchError(failure)
            finally:
                if objects.poll() is None:
                    objects.kill()
    except (OSError, subprocess.TimeoutExpired):
        raise DispatchError(failure) from None


def pack(home: Path, archive: IO[bytes], brief: Path, objects: Path, *, inbox: Path | None = None, launch: Path | None = None) -> None:
    files = {"brief.md": brief, INPUT_PACK: objects}
    if launch is not None:
        files["launch.json"] = launch
    with tarfile.open(fileobj=archive, mode="w") as outgoing:
        for name, path in files.items():
            with path.open("rb") as source:
                entry = tarfile.TarInfo(name)
                entry.mode = 0o444
                entry.size = os.fstat(source.fileno()).st_size
                outgoing.addfile(entry, source)
        if inbox is not None:
            _attachments.add_to_archive(home, inbox, outgoing)
    archive.seek(0)


class AttachmentTransferStoppedError(_attachments.AttachmentError):
    def __init__(self) -> None:
        super().__init__("stop requested during input transfer")


def send_archive(
    home: Path,
    launch_id: str,
    command: list[str],
    source: IO[bytes],
    *,
    environment: Mapping[str, str],
    label: str,
    idle_seconds: float = 30,
    finish_seconds: float = 900,
) -> None:
    if _stop_event.stop_raised(home, launch_id=launch_id):
        raise AttachmentTransferStoppedError
    size = os.fstat(source.fileno()).st_size
    print(f"Sending {label}...", file=sys.stderr, flush=True)
    try:
        process = subprocess.Popen(
            _native_command(command[0], command[1:]),
            env=environment,
            stdin=source,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=hidden_creation_flags(),
        )
        try:
            now = time.monotonic()
            deadline = now + (idle_seconds if size else finish_seconds)
            report_at = now + _attachments.PROGRESS_SECONDS
            offset = 0
            while True:
                if _stop_event.stop_raised(home, launch_id=launch_id):
                    raise AttachmentTransferStoppedError
                remaining = deadline - time.monotonic()
                try:
                    code = process.wait(timeout=max(0, min(_stop_event.CHECK_SECONDS, remaining)))
                except subprocess.TimeoutExpired:
                    pass
                else:
                    break
                now = time.monotonic()
                if offset < size:
                    # The transport inherits the archive's file position, which advances as it reads.
                    position = os.lseek(source.fileno(), 0, os.SEEK_CUR)
                    if position > offset:
                        offset = position
                        deadline = now + (finish_seconds if position >= size else idle_seconds)
                if now >= deadline:
                    raise _attachments.AttachmentError(DELIVERY_FAILED)
                if now >= report_at:
                    print(f"Still sending {label}...", file=sys.stderr, flush=True)
                    report_at = now + _attachments.PROGRESS_SECONDS
        finally:
            # Popen's context manager waits without a timeout.
            if process.poll() is None:
                with suppress(psutil.Error):
                    _process.end_tree(psutil.Process(process.pid))
                with suppress(subprocess.TimeoutExpired):
                    process.wait(timeout=_stop_event.CHECK_SECONDS)
    except OSError:
        raise _attachments.AttachmentError(DELIVERY_FAILED) from None
    if _stop_event.stop_raised(home, launch_id=launch_id):
        raise AttachmentTransferStoppedError
    if code:
        raise _attachments.AttachmentError(DELIVERY_FAILED)
