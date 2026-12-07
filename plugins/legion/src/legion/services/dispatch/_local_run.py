# Standard placement: the named run on this host, in a private folder under the Legion home.

import json
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import IO, Literal

from legion.core import _exchange_archive, _home, _settings_io
from legion.core._attachment_inbox import INBOX
from legion.core._run import _native_command, launch_environment
from legion.core._settings_models import Agent
from legion.services.runs import _named_run
from legion.services.accounts._account_command import account_command
from legion.services.accounts._launchers import LauncherError
from legion.services.dispatch import _target_git, _journal
from legion.services.dispatch._admit import member_environment, selected_account
from legion.services.dispatch._exchange import CollectError, local_run_folder
from legion.services.foundry._az import AzAccessToken, check_token
from legion.services.foundry.copilot import write_provider
from legion.services.limits.limit_probes import Measurement, probe


def _refused[T](action: Callable[[], T]) -> T:
    try:
        return action()
    except _named_run.RunRefusalError as error:
        raise CollectError(str(error)) from None
    except OSError as error:
        raise CollectError(f"local run: {error.strerror or error}") from None


@dataclass(frozen=True)
class LocalRun:
    home: Path
    token: str
    dispatch_id: str

    owes_cleanup_from_probe = False
    cleanup_label = "local cleanup"
    poll_seconds = 1
    location = "this host"
    worker_identity = None

    def _run(self) -> _named_run.NamedRun:
        return _named_run.NamedRun(local_run_folder(self.home, self.token), within=self.home)

    def prepare(self, agent: Agent, repo: Path, worktree: Path) -> None:
        pass

    def probe(self, agent: Agent, cwd: Path, deadline: float) -> Measurement:
        with tempfile.TemporaryDirectory(prefix="legion-limits-") as folder:
            return probe(agent.tool, account_command(agent, self.home), Path(folder), deadline)

    def stage(self, home: Path, commit: str, launch_id: str, archive: IO[bytes]) -> None:
        _refused(lambda: self._run().stage(commit, archive))
        _refused(lambda: self._keep_author(commit))

    def _keep_author(self, commit: str) -> None:
        # The private checkout has none of the target's Git configuration, so a commit needs the same author Docker gets.
        row = _journal.get(self.home, self.dispatch_id)
        if row is None:
            raise CollectError(f"unknown dispatch {self.dispatch_id}")
        target = _target_git.Target(Path(json.loads(row["request"])["worktree"]), commit, json.loads(row["launch"])["ref"])
        for key, value in zip(("user.name", "user.email"), _target_git.author(target), strict=True):
            _exchange_archive.git(local_run_folder(self.home, self.token) / "repo", "config", key, value)

    def start(self, account: str) -> None:
        command = [sys.executable, "-I", "-m", "legion.services.dispatch._local_run", str(self.home), str(local_run_folder(self.home, self.token)), account]
        _refused(lambda: self._run().start(lambda: (command, launch_environment())))

    def state(self, *, deadline: float | None = None) -> str:
        return _refused(self._run().state)

    def stop(self) -> Literal["sealed", "unknown"]:
        return _refused(self._run().stop)

    def result(self, archive: IO[bytes]) -> None:
        _refused(lambda: self._run().result(archive))

    def discard(self) -> None:
        _refused(self._run().discard)

    def progress(self) -> str:
        reply = BytesIO()
        _refused(lambda: self._run().progress(reply))
        return reply.getvalue().decode("utf-8")


class FoundrySignInError(Exception):
    pass


def foundry_token() -> AzAccessToken:
    try:
        return check_token(login=False, timeout=30)
    except (ValueError, OSError):
        raise FoundrySignInError("foundry sign-in needed: run az login, then dispatch again") from None


def _prepare(home: Path, run: Path, agent: Agent, launch: _named_run.Launch, provider: list[Path]) -> _named_run.MemberCommand:
    try:
        command = account_command(agent, home, token_check=foundry_token)
        inbox = run / INBOX
        environment = command.environment(member_environment(run / _exchange_archive.INPUT_BRIEF, inbox if inbox.is_dir() and _home.owner_path_safe(inbox, run) else None))
        environment["LEGION_PRIVATE_CHECKOUT"] = "1"
        if command.provider_file:
            write_provider(*command.provider_file)
            provider.append(command.provider_file[0])
        words = command.words(launch.args)
    except (LauncherError, FoundrySignInError, OSError, ValueError) as error:
        raise ValueError("could not prepare the member") from error
    return _named_run.MemberCommand(agent.tool, _native_command(words[0], words[1:]), environment, eligible=agent.provider is None, zone=None)


def _supervise(home: Path, folder: Path, account: str) -> None:
    run = _named_run.NamedRun(folder, within=home)
    try:
        agent = selected_account(home, account)
    except _settings_io.SettingsError:
        agent = None
    if agent is None:
        run.seal_failure(f"account {account} is not set up")
        return
    provider: list[Path] = []
    try:
        run.supervise(lambda launch: _prepare(home, folder, agent, launch, provider))
    finally:
        # The tool has stopped; its token file must not outlive it.
        for path in provider:
            path.unlink(missing_ok=True)


if __name__ == "__main__":
    _supervise(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
