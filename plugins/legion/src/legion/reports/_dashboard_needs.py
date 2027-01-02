# Count current requests in saved Guardian handoffs.
from legion.services.dashboard._models import DashboardNeed


def total(needs: list[DashboardNeed]) -> int:
    return sum(not need.older for need in needs)
