from __future__ import annotations

from typing import TYPE_CHECKING

from legion.cli.reports._limits import LimitsReport
from legion.cli.reports._report import Reading

if TYPE_CHECKING:
    from legion.console import View
    from legion.services.limits import AccountLimits


class LimitsDetailsReport(LimitsReport):
    def view(self, reading: Reading[list[AccountLimits]]) -> View:
        from legion.cli._limits_view import limits_details_view

        return limits_details_view(reading.data)
