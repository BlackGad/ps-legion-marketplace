import math
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from email.utils import parsedate_to_datetime
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePath

from legion.services.accounts._account_command import AccountCommand
from legion.services.limits._hit import epoch_reset
from legion.services.limits._models import LimitRow
from legion.services.limits._readings import FRESH_SECONDS
from legion.services.limits.limit_probes._stdio import ProbeError, Stdio, open_stdio
from legion.services.limits.limit_probes.codex import window_name


PROBE_SECONDS = 5
ARGUMENTS = {
    "codex": ["app-server", "--listen", "stdio://"],
    "copilot": ["--headless", "--no-auto-update", "--stdio"],
    "claude": ["--print", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", "--setting-sources", "", "--strict-mcp-config", "--no-session-persistence"],
}
AUTH_PREFIXES = ("ANTHROPIC_", "CLAUDE_CODE_", "CODEX_", "OPENAI_", "COPILOT_", "GH_", "GITHUB_", "AZURE_OPENAI_")
AMBIENT_HOOKS = {"BASH_ENV", "ENV", "NODE_OPTIONS", "GIT_DIR", "GIT_WORK_TREE", "GIT_ASKPASS", "SSH_ASKPASS", "CLAUDE_ENV_FILE"}


@dataclass(frozen=True)
class Measurement:
    rows: list[LimitRow]
    observed_at: float
    blocked_until: datetime | None


class ThrottledError(ProbeError):
    def __init__(self, retry_at: float | None) -> None:
        super().__init__("check throttled")
        self.retry_at = retry_at


def _object(value: object) -> dict[str, object]:
    return value if isinstance(value, dict) else {}


def _number(value: object) -> int | Decimal | None:
    if type(value) is int:
        return value
    if isinstance(value, Decimal) and value.is_finite():
        return value
    return None


def _instant(value: object) -> datetime | None:
    try:
        if (number := _number(value)) is not None:
            return epoch_reset(float(number))
        if isinstance(value, str):
            parsed = datetime.fromisoformat(value)
            return parsed.astimezone(UTC) if parsed.tzinfo is not None else None
    except (OverflowError, OSError, ValueError):
        pass
    return None


def _retry_deadline(error: dict[str, object], now: float) -> float | None:
    if (at := _instant(error.get("retryAt"))) is not None:
        return at.timestamp()
    headers = _object(error.get("headers"))
    retry_after = next((value for name, value in headers.items() if name.lower() == "retry-after"), error.get("retryAfter"))
    if isinstance(retry_after, str):
        if retry_after.isascii() and retry_after.isdecimal() and len(retry_after) < 12:
            return now + int(retry_after)
        try:
            parsed = parsedate_to_datetime(retry_after)
            return parsed.timestamp() if parsed.tzinfo is not None else None
        except (OverflowError, OSError, ValueError):
            return None
    for value, divisor in ((retry_after, 1), (error.get("retryAfterSeconds"), 1), (error.get("retryAfterMs"), 1000)):
        if (number := _number(value)) is not None:
            delay = float(number) / divisor
            if math.isfinite(delay) and delay > 0:
                return now + delay
    return None


def _response_error(error: object, data: object = None) -> None:
    details = _object(error)
    fields = details | _object(details.get("data")) | _object(data)
    codes = [fields.get(key) for key in ("status", "statusCode", "httpStatus", "code")]
    if 401 in codes or 403 in codes:
        raise ProbeError("check unauthorized")
    if 429 in codes:
        raise ThrottledError(_retry_deadline(fields, time.time()))
    if -32601 in codes:
        raise ProbeError("no limit readout")
    raise ProbeError("check failed")


def _rpc(pipe: Stdio, id: int, method: str, params: dict[str, object] | None = None) -> dict[str, object]:
    request: dict[str, object] = {"id": id, "method": method}
    if pipe.framed:
        request["jsonrpc"] = "2.0"
    if params is not None:
        request["params"] = params
    pipe.send(request)
    while True:
        response = pipe.receive()
        if type(response.get("id")) is int and response["id"] == id and "method" not in response:
            if "error" in response:
                _response_error(response["error"])
            if isinstance(result := response.get("result"), dict):
                return result
        elif "id" not in response and isinstance(response.get("method"), str):
            continue
        raise ProbeError("check failed")


def _control(pipe: Stdio, subtype: str, **fields: object) -> dict[str, object]:
    pipe.send({"type": "control_request", "request_id": subtype, "request": {"subtype": subtype, **fields}})
    while True:
        message = pipe.receive()
        if message.get("type") in ("system", "keep_alive"):
            continue
        response = _object(message.get("response"))
        if message.get("type") != "control_response" or response.get("request_id") != subtype:
            raise ProbeError("check failed")
        if response.get("subtype") == "success":
            return _object(response.get("response"))
        if response.get("subtype") == "error":
            if isinstance(response.get("error"), dict) or any(key in response for key in ("status", "statusCode", "httpStatus", "code")):
                _response_error(response.get("error"), response)
            raise ProbeError("no limit readout")
        raise ProbeError("check failed")


def _identified(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _observed(data: dict[str, object], requested_at: float, *, require_freshness: bool = False) -> float:
    observed = data.get("observedAt", data.get("observed_at"))
    if observed is not None:
        number = _number(observed)
        if number is None:
            parsed = _instant(observed)
            timestamp = parsed.timestamp() if parsed is not None else 0
        else:
            timestamp = float(number)
        if 0 < timestamp <= time.time():
            return timestamp
    elif (not require_freshness and data.get("cached") is not True) or data.get("cached") is False:
        return requested_at
    raise ProbeError("no limit readout")


def _percent(value: object) -> int | Decimal | None:
    number = _number(value)
    return number if number is not None and 0 <= number <= 100 else None


def _row(name: str, used: int | Decimal | None, reset: object, *, status: str = "unknown") -> LimitRow:
    return LimitRow(window=name, used="unknown" if used is None else f"{round(used)}%", reset_at=_instant(reset), status=status)


def _codex(pipe: Stdio) -> Measurement:
    _rpc(pipe, 1, "initialize", {"clientInfo": {"name": "legion", "version": "1"}})
    pipe.send({"method": "initialized"})
    identity = _object(_rpc(pipe, 2, "account/read", {"refreshToken": False}).get("account"))
    if identity.get("type") != "chatgpt" or not _identified(identity.get("email")):
        raise ProbeError("account identity unavailable")
    requested_at = time.time()
    data = _rpc(pipe, 3, "account/rateLimits/read")
    buckets = _object(data.get("rateLimitsByLimitId")) or {"": data.get("rateLimits")}
    rows = []
    exhausted = []
    for key, value in buckets.items():
        bucket = _object(value)
        limit_id = bucket.get("limitId")
        for name in ("primary", "secondary"):
            window = _object(bucket.get(name))
            if not window:
                continue
            used = _percent(window.get("usedPercent"))
            duration = window.get("windowDurationMins")
            minutes = duration if isinstance(duration, int) and not isinstance(duration, bool) and duration > 0 else None
            row = _row(window_name(minutes, name), used, window.get("resetsAt")).model_copy(
                update={"limit_id": key or (limit_id if isinstance(limit_id, str) else None), "window_role": name, "window_minutes": minutes},
            )
            rows.append(row)
            if used == 100 and row.reset_at is not None:
                exhausted.append(row.reset_at)
    return Measurement(rows, _observed(data, requested_at), max(exhausted, default=None))


def _copilot(pipe: Stdio) -> Measurement:
    identity = _rpc(pipe, 1, "auth.getStatus", {})
    if identity.get("isAuthenticated") is not True or identity.get("authType") not in ("oauth", "user") or not _identified(identity.get("login")):
        raise ProbeError("account identity unavailable")
    requested_at = time.time()
    data = _rpc(pipe, 2, "account.getQuota", {})
    rows = []
    exhausted = []
    for name, value in _object(data.get("quotaSnapshots")).items():
        quota = _object(value)
        if not quota:
            continue
        remaining = _percent(quota.get("remainingPercentage", quota.get("percentRemaining")))
        entitlement = _number(quota.get("entitlement"))
        overage = quota.get("overageAllowed")
        unlimited = entitlement == -1 or quota.get("unlimited") is True or quota.get("isUnlimited") is True
        if unlimited:
            status = "unlimited"
        elif overage is True:
            status = "overage enabled"
        elif entitlement is None or entitlement <= 0:
            status = "entitlement unknown"
        else:
            status = "unknown"
        used = None if unlimited or remaining is None else 100 - remaining
        row = _row(name, used, quota.get("resetDate"), status=status)
        rows.append(row)
        if remaining == 0 and not unlimited and entitlement is not None and entitlement > 0 and overage is False and row.reset_at is not None:
            exhausted.append(row.reset_at)
    return Measurement(rows, _observed(data, requested_at), max(exhausted, default=None))


def _claude(pipe: Stdio) -> Measurement:
    identity = _object(_control(pipe, "initialize", hooks={}).get("account"))
    if not _identified(identity.get("email")) or not _identified(identity.get("subscriptionType")) or identity.get("apiKeySource") not in (None, "none"):
        raise ProbeError("account identity unavailable")
    requested_at = time.time()
    data = _control(pipe, "get_usage")
    usage = _object(data.get("usage")) or data
    rows = []
    exhausted = []
    for name, value in usage.items():
        if not re.fullmatch(r"(?:five_hour|seven_day)(?:_[a-z0-9_]{1,40})?", name):
            continue
        window = _object(value)
        used = _percent(window.get("utilization"))
        row = _row(name, used, window.get("resets_at"))
        rows.append(row)
        if used == 100 and row.reset_at is not None:
            exhausted.append(row.reset_at)
    return Measurement(rows, _observed(usage | data, requested_at, require_freshness=True), max(exhausted, default=None))


# Run one exchange with an already selected command and account environment.
def probe(tool: str, command: AccountCommand, cwd: Path, deadline: float) -> Measurement:
    config_variable = {"codex": "CODEX_HOME", "copilot": "COPILOT_HOME", "claude": "CLAUDE_CONFIG_DIR"}[tool]
    return probe_stdio(tool, command.words(ARGUMENTS[tool]), probe_account_environment(command, config_variable, cwd), cwd, deadline)


def probe_account_environment(command: AccountCommand, config_variable: str, cwd: Path) -> dict[str, str]:
    environment = {key: value for key, value in command.environment().items() if key == config_variable or (not key.upper().startswith(AUTH_PREFIXES) and key.upper() not in AMBIENT_HOOKS)}
    return environment | probe_environment(cwd)


def probe_environment(cwd: PurePath) -> dict[str, str]:
    return {
        "CI": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GH_PROMPT_DISABLED": "1",
        "GH_CONFIG_DIR": str(cwd),
        "GIT_CEILING_DIRECTORIES": str(cwd.parent),
        "GIT_CONFIG_NOSYSTEM": "1",
        "DISABLE_AUTOUPDATER": "1",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
    }


def probe_stdio(
    tool: str,
    words: Sequence[str],
    environment: Mapping[str, str],
    cwd: Path,
    deadline: float,
    *,
    wait_for_exit: bool = False,
    unreachable_exit_code: int | None = None,
) -> Measurement:
    readers = {"codex": _codex, "copilot": _copilot, "claude": _claude}
    with open_stdio(words, environment, cwd, deadline, framed=tool == "copilot", wait_for_exit=wait_for_exit, unreachable_exit_code=unreachable_exit_code) as pipe:
        measurement = readers[tool](pipe)
    if time.monotonic() >= deadline:
        raise ProbeError("check timed out")
    if not measurement.rows:
        raise ProbeError("no limit readout")
    if 0 <= time.time() - measurement.observed_at < FRESH_SECONDS:
        return measurement
    return Measurement(measurement.rows, measurement.observed_at, None)
