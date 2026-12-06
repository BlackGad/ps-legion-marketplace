import math
from datetime import UTC, datetime


def format_reset_time(unix_seconds: float) -> str:
    try:
        return datetime.fromtimestamp(unix_seconds, UTC).astimezone().strftime("%Y-%m-%d %H:%M")
    except (OSError, OverflowError, ValueError):
        return "unknown"


# round() rounds half to even, as PowerShell's [math]::Round does.
def format_used_percent(percent: float) -> str:
    return f"{round(percent)}%" if math.isfinite(percent) else "unknown"
