# Host-side SSH exchange for a worker run.

import re
import subprocess
import sys
import tarfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from threading import Event, Timer
from typing import IO, Literal

from legion.core import _exchange_archive
from legion.core._run import hidden_creation_flags
from legion.core._settings_models import Agent
from legion.services import workers
from legion.services.dispatch import _exchange
from legion.services.dispatch._exchange import CollectError
from legion.services.limits.limit_probes import Measurement, ProbeError, probe_stdio
from legion.services.workers._setup import _refusal

_PROTOCOL = str(_exchange_archive.EXCHANGE_PROTOCOL)
# One header and at most one padding block per named member, then the end marker and record padding.
_RESULT_WIRE_LIMIT = sum(_exchange_archive.RESULT_LIMITS.values()) + tarfile.BLOCKSIZE * (2 * len(_exchange_archive.RESULT_LIMITS) + 2) + tarfile.RECORDSIZE
# Each invalid source byte can become a three-byte replacement character.
_PROGRESS_TEXT_LIMIT = 3 * _exchange_archive.PROGRESS_BYTES
_PROGRESS_WIRE_LIMIT = _PROGRESS_TEXT_LIMIT + len(b"skipped 18446744073709551615 bytes\n")


def _ssh_diagnostic(stderr: IO[bytes]) -> bytes:
    prefix = stderr.read(4096)
    while stderr.read(65536):
        pass
    return prefix


def probe_account(worker: str, identity: str, agent: Agent, cwd: Path, deadline: float) -> Measurement:
    try:
        call = workers.connect(worker, "probe", _PROTOCOL, identity, agent.id, deadline=deadline)
    except workers.WorkerError:
        raise ProbeError("worker unreachable") from None
    return probe_stdio(agent.tool, call.command, call.environment, cwd, deadline, wait_for_exit=True, unreachable_exit_code=255)


@dataclass(frozen=True)
class RemoteRun:
    worker: str
    identity: str
    token: str

    cleanup_label = "remote cleanup"
    # Each state read is an SSH round trip.
    poll_seconds = 10

    @property
    def location(self) -> str:
        return f"worker {self.worker}"

    @property
    def worker_identity(self) -> str:
        return self.identity

    def probe(self, agent: Agent, cwd: Path, deadline: float) -> Measurement:
        return probe_account(self.worker, self.identity, agent, cwd, deadline)

    def _unreachable(self) -> CollectError:
        return CollectError(f"worker {self.worker} cannot be reached; try again later.", exit_code=4)

    def _call(self, verb: str, *operands: str, timeout: float = 30, deadline: float | None = None) -> bytes:
        try:
            reply = workers.run(self.worker, verb, _PROTOCOL, self.identity, self.token, *operands, timeout=timeout, deadline=deadline)
        except workers.WorkerError as error:
            raise CollectError(str(error)) from None
        if reply.failure:
            raise self._unreachable()
        if reply.code:
            raise CollectError(_refusal(self.worker, reply.out))
        return reply.out

    def stage(self, home: Path, commit: str, launch_id: str, archive: IO[bytes]) -> None:
        try:
            call = workers.connect(self.worker, "stage", _PROTOCOL, self.identity, self.token, commit)
        except workers.WorkerError as error:
            raise CollectError(str(error)) from None
        _exchange.send_archive(home, launch_id, call.command, archive, environment=call.environment, label=f"inputs to {self.location}")

    def start(self, account: str) -> None:
        self._call("start", account)

    def state(self, *, deadline: float | None = None) -> str:
        reply = self._call("state", deadline=deadline).rstrip(b"\r\n")
        if reply not in {b"absent", b"staged", b"finished", b"unknown"} and not re.fullmatch(rb"running [0-9]{1,32}", reply):
            raise CollectError(f"worker {self.worker}: invalid state reply.")
        return reply.decode("ascii")

    def result(self, archive: IO[bytes]) -> None:
        self._download("result", archive, limit=_RESULT_WIRE_LIMIT, timeout=900, label="result archive")

    def _download(self, verb: str, destination: IO[bytes], *, limit: int, timeout: float, label: str) -> None:
        try:
            call = workers.connect(self.worker, verb, _PROTOCOL, self.identity, self.token)
        except workers.WorkerError as error:
            raise CollectError(str(error)) from None
        if verb == "result":
            print(f"Receiving result from worker {self.worker}...", file=sys.stderr, flush=True)
        try:
            code, diagnostic = self._receive(call, destination, limit=limit, timeout=timeout, label=label)
        except (OSError, subprocess.TimeoutExpired):
            raise self._unreachable() from None
        if workers.classify(code, diagnostic):
            raise self._unreachable()
        if code:
            destination.seek(0)
            raise CollectError(_refusal(self.worker, destination.read(512)))

    def _receive(self, call: workers.Call, destination: IO[bytes], *, limit: int, timeout: float, label: str) -> tuple[int, bytes]:
        with (
            subprocess.Popen(
                call.command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=call.environment,
                creationflags=hidden_creation_flags(),
            ) as process,
            ThreadPoolExecutor(max_workers=1) as executor,
        ):
            assert process.stdout is not None
            assert process.stderr is not None
            timed_out = Event()

            def kill() -> None:
                with suppress(OSError):
                    process.kill()

            def expire() -> None:
                timed_out.set()
                kill()

            timer = Timer(timeout, expire)
            timer.start()
            try:
                diagnostic = executor.submit(_ssh_diagnostic, process.stderr)
                remaining = limit
                while chunk := process.stdout.read(min(remaining + 1, 65536)):
                    if len(chunk) > remaining:
                        raise CollectError(f"worker {self.worker}: {label} exceeds the transfer limit")
                    destination.write(chunk)
                    remaining -= len(chunk)
                code = process.wait()
                stderr = diagnostic.result()
                if timed_out.is_set():
                    raise self._unreachable()
                return code, stderr
            finally:
                timer.cancel()
                kill()
                process.stdout.close()

    def stop(self) -> Literal["sealed", "unknown"]:
        reply = self._call("stop", timeout=45).rstrip(b"\r\n")
        if reply == b"sealed":
            return "sealed"
        if reply == b"unknown":
            return "unknown"
        raise CollectError(f"worker {self.worker}: invalid stop reply.")

    def discard(self) -> None:
        if self._call("discard").rstrip(b"\r\n") not in {b"discarded", b"skip: worker run (already done)", b"absent"}:
            raise CollectError(f"worker {self.worker}: invalid discard reply.")

    def progress(self) -> str:
        reply = BytesIO()
        self._download("progress", reply, limit=_PROGRESS_WIRE_LIMIT, timeout=30, label="progress reply")
        data = reply.getvalue()
        header, newline, body = data.partition(b"\n")
        if not newline or not re.fullmatch(rb"skipped [0-9]{1,20} bytes", header) or len(body) > _PROGRESS_TEXT_LIMIT:
            raise CollectError(f"worker {self.worker}: invalid progress reply.")
        return data.decode("utf-8", errors="replace")
