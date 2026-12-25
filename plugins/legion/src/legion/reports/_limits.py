from __future__ import annotations

import os
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from legion.reports._report import Reading, report_errors

if TYPE_CHECKING:
    from legion.console import Cell, View
    from legion.services.limits import AccountLimits


class LimitsReport:
    def __init__(
        self,
        home: Path | None,
        accounts: Sequence[str] = (),
        *,
        all_accounts: bool = True,
        progress: Callable[[str], None] | None = None,
        command: str = "legion",
        details: bool = False,
        chat: bool = False,
    ) -> None:
        self.home = home
        self.accounts = accounts
        self.all_accounts = all_accounts
        self.progress = progress
        self.command = command
        self.details = details
        self.chat = chat  # A chat gets no commands to type.

    def read(self) -> Reading[list[AccountLimits]]:
        from legion.core._plugin import PackagedToolsError
        from legion.services.dispatch._remote_run import probe_worker_account
        from legion.services.limits import configured_accounts, limits
        from legion.services.limits.limit_probes import LimitsError

        with report_errors(LimitsError, PackagedToolsError):
            accounts = self.accounts
            if not accounts:
                configured = configured_accounts(self.home)
                if not configured:
                    return Reading([])
                if self.all_accounts:
                    accounts = [agent.id for agent in configured]
            return Reading(limits(self.home, accounts, progress=self.progress, remote_probe=probe_worker_account))

    def capacity(self) -> dict[str, Cell]:
        from legion.reports._limits_view import remaining_capacity_cell

        return {item.account: remaining_capacity_cell(item) for item in self.read().data}

    def view(self, reading: Reading[list[AccountLimits]]) -> View:
        from legion.reports._limits_view import limits_details_view, limits_view
        from legion.console import Lines, View
        from legion.core._home import legion_home
        from legion.core._launch_record import LAUNCH_ID, read_launch_account
        from legion.core._output import NO_ACCOUNTS
        from legion.core._plugin import PackagedToolsError

        if not reading.data:
            empty = "No accounts yet." if self.chat else NO_ACCOUNTS.replace("legion account add", f"{self.command} account add")
            return View([Lines([], empty=empty)])
        if self.details:
            return limits_details_view(reading.data)
        launch = os.environ.get(LAUNCH_ID)
        session = read_launch_account(legion_home(self.home), launch) if launch else ""
        with report_errors(PackagedToolsError):
            return limits_view(reading.data, session=session, chat=self.chat)
