from collections.abc import Callable

_DAY_SECONDS = 24 * 60 * 60


# How long a finished letter can be read. The owner's number is read each time it is needed.
class FinishedRetention:
    def __init__(self, days: Callable[[], int | None], clock: Callable[[], float]) -> None:
        self.days = days
        self.clock = clock

    # A letter finished at or before this time is over. While the number is unknown, none is.
    def cutoff(self) -> float:
        days = self.days()
        return 0.0 if days is None else self.cutoff_after(days)

    def cutoff_after(self, days: int) -> float:
        return self.clock() - days * _DAY_SECONDS
