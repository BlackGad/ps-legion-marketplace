import math
import re
import subprocess
import time
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePath
from uuid import uuid4

from legion.services.accounts._account_command import AccountCommand
from legion.services.limits._hit import epoch_reset
from legion.services.limits._models import LimitRow
from legion.services.limits.limit_probes._claude_http import read_usage, retry_after_time
from legion.services.limits.limit_probes._stdio import ProbeError, Stdio, open_stdio


PROBE_SECONDS = 5
ARGUMENTS = {
    "codex": ["app-server", "--listen", "stdio://"],
    "copilot": ["--headless", "--no-auto-update", "--stdio"],
}
AUTH_PREFIXES = ("ANTHROPIC_", "CLAUDE_CODE_", "CODEX_", "OPENAI_", "COPILOT_", "GH_", "GITHUB_", "AZURE_OPENAI_")
AMBIENT_HOOKS = {"BASH_ENV", "ENV", "NODE_OPTIONS", "GIT_DIR", "GIT_WORK_TREE", "GIT_ASKPASS", "SSH_ASKPASS", "CLAUDE_ENV_FILE"}

# Provider fields can contain arbitrary text. Only recognized names become display labels.
CODEX_BUCKET = re.compile(r"codex|fast|gpt[-_][0-9]{1,2}(?:[._][0-9]{1,2})?(?:[-_](?:codex|mini|nano|pro|spark)){0,3}")
COPILOT_BUDGETS = {"chat", "completions", "premium_interactions", "session", "weekly"}
CLAUDE_WINDOWS = {"five_hour", "seven_day", "seven_day_sonnet", "seven_day_opus", "seven_day_oauth_apps", "seven_day_cowork", "session", "weekly", "weekly_scoped", "daily"}
CLAUDE_GROUPS = {"account", "model", "organization", "subscription", "weekly", "workspace"}
CLAUDE_MODEL = re.compile(r"(?:claude-)?(?:opus|sonnet|haiku|fable)(?:-[0-9]{1,2}){0,2}(?:-[0-9]{8})?")


@dataclass(frozen=True)
class Measurement:
    rows: list[LimitRow]
    observed_at: float
    # None is the account-wide scope. Other keys are explicit model IDs.
    blocks: dict[str | None, datetime]


def _keep_block(blocks: dict[str | None, datetime], model: str | None, reset: datetime | None) -> None:
    if reset is not None and (model not in blocks or reset > blocks[model]):
        blocks[model] = reset


class ThrottledError(ProbeError):
    def __init__(self, retry_at: float | None) -> None:
        super().__init__("check throttled")
        self.retry_at = retry_at


def _object(value: object) -> dict[str, object]:
    return value if isinstance(value, dict) else {}


def _number(value: object) -> int | Decimal | None:
    if type(value) is int:
        return value
    if type(value) is float and math.isfinite(value):
        return Decimal(str(value))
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
        return retry_after_time(retry_after, now)
    for value, divisor in ((retry_after, 1), (error.get("retryAfterSeconds"), 1), (error.get("retryAfterMs"), 1000)):
        if (number := _number(value)) is not None:
            delay = float(number) / divisor
            if math.isfinite(delay) and delay > 0:
                return now + delay
    return None


def _response_error(error: object) -> None:
    details = _object(error)
    fields = details | _object(details.get("data"))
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


def _identified(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _percent(value: object) -> int | Decimal | None:
    number = _number(value)
    return number if number is not None and 0 <= number <= 100 else None


def _row(name: str, used: int | Decimal | None, reset: object, *, status: str = "unknown") -> LimitRow:
    return LimitRow(window=name, used="unknown" if used is None else f"{round(used)}%", reset_at=_instant(reset), status=status)


def _window_name(minutes: int | None, fallback: str) -> str:
    if minutes is None:
        return fallback
    if minutes % 1440 == 0:
        return f"{minutes // 1440}d"
    if minutes % 60 == 0:
        return f"{minutes // 60}h"
    return f"{minutes}m"


def _codex(pipe: Stdio) -> Measurement:
    _rpc(pipe, 1, "initialize", {"clientInfo": {"name": "legion", "version": "1"}})
    pipe.send({"method": "initialized"})
    identity = _object(_rpc(pipe, 2, "account/read", {"refreshToken": False}).get("account"))
    if identity.get("type") != "chatgpt" or not _identified(identity.get("email")):
        raise ProbeError("account identity unavailable")
    data = _rpc(pipe, 3, "account/rateLimits/read", {"excludeResetCreditDetails": True})
    checked_at = time.time()
    if data.get("cached") is True:
        raise ProbeError("no limit readout")
    buckets = _object(data.get("rateLimitsByLimitId")) or {"": data.get("rateLimits")}
    rows = []
    blocks: dict[str | None, datetime] = {}
    for index, (key, value) in enumerate(buckets.items(), 1):
        bucket = _object(value)
        limit_id = key or bucket.get("limitId")
        model = limit_id if isinstance(limit_id, str) else None
        label = model if model is None or CODEX_BUCKET.fullmatch(model) else f"bucket {index}"
        for name in ("primary", "secondary"):
            window = _object(bucket.get(name))
            if not window:
                continue
            used = _percent(window.get("usedPercent"))
            duration = window.get("windowDurationMins")
            minutes = duration if isinstance(duration, int) and not isinstance(duration, bool) and duration > 0 else None
            row = _row(_window_name(minutes, name), used, window.get("resetsAt")).model_copy(
                update={"limit_id": label, "window_role": name, "window_minutes": minutes},
            )
            rows.append(row)
            if used == 100 and (limit_id is None or model):
                _keep_block(blocks, None if limit_id == "codex" else model, row.reset_at)
    return Measurement(rows, checked_at, blocks)


def _copilot_timeout(phase: str, started: float) -> ProbeError:
    return ProbeError(f"check timed out during Copilot {phase} ({time.monotonic() - started:.2f} s)")


def _copilot_rpc(pipe: Stdio, phase: str, started: float, request_id: int, method: str, params: dict[str, object]) -> dict[str, object]:
    try:
        return _rpc(pipe, request_id, method, params)
    except ProbeError as error:
        if error.reason == "check timed out":
            raise _copilot_timeout(phase, started) from None
        raise


def _copilot(pipe: Stdio, started: float) -> Measurement:
    identity = _copilot_rpc(pipe, "auth", started, 1, "auth.getStatus", {})
    if identity.get("isAuthenticated") is not True or identity.get("authType") not in ("oauth", "user") or not _identified(identity.get("login")):
        raise ProbeError("account identity unavailable")
    session_id = str(uuid4())
    session: dict[str, object] = {"sessionId": session_id}
    created = _copilot_rpc(
        pipe,
        "session startup",
        time.monotonic(),
        2,
        "session.create",
        {
            **session,
            "enableConfigDiscovery": False,
            "hooks": {"enableRepositoryHooks": False, "enableHostHooks": False},
        },
    )
    if created.get("sessionId") != session_id:
        raise ProbeError("check failed")
    try:
        refresh_started = time.monotonic()
        requested_at = datetime.now(UTC).timestamp()
        data = _copilot_rpc(pipe, "quota refresh", refresh_started, 3, "session.quota.refresh", session)
        return _copilot_measurement(data, requested_at, time.time())
    finally:
        # An empty session is safe to discard on a best-effort basis.
        with suppress(ProbeError, OSError):
            _rpc(pipe, 4, "session.delete", session)


def _copilot_measurement(data: dict[str, object], requested_at: float, checked_at: float) -> Measurement:
    rows = []
    blocks: dict[str | None, datetime] = {}
    snapshots = _object(data.get("snapshots"))
    provider_quotas = data.get("providerQuotas")
    rolling_windows = dict.fromkeys(name for name in snapshots if name in ("session", "weekly"))
    # Copilot serializes refresh timestamps to milliseconds.
    refresh_start = math.floor(requested_at * 1000) / 1000
    for index, value in enumerate(provider_quotas if isinstance(provider_quotas, list) else [], 1):
        quota = _object(value)
        if _object(quota.get("provider")).get("kind") != "copilot":
            continue
        compatibility_key = quota.get("compatibilityKey")
        quota_id = quota.get("quotaId")
        name = quota_id if quota_id in ("session", "weekly") else compatibility_key or quota_id
        if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}", name):
            continue
        if name in ("session", "weekly"):
            rolling_windows.setdefault(name)
        observed = _instant(quota.get("observedAt"))
        if (
            quota.get("observationKind") != "account_snapshot"
            or quota.get("acquisitionStatus") != "succeeded"
            or observed is None
            or not refresh_start <= observed.timestamp() <= checked_at
            or quota.get("quantityKind") != "authoritative_budget"
            or quota.get("unit") not in ("requests", "ai_credits", "tokens")
        ):
            continue
        snapshot = _object(snapshots.get(name)) if compatibility_key == name else {}
        label = name if name in COPILOT_BUDGETS else f"budget {index}"
        row, block = _copilot_budget(label, _object(quota.get("budgetMetadata")), snapshot)
        rows.append(row)
        if block:
            _keep_block(blocks, None, row.reset_at)
    present = {row.window for row in rows}
    rows.extend(_row(name, None, None) for name in rolling_windows if name not in present)
    return Measurement(rows, checked_at, blocks)


def _copilot_budget(name: str, budget: dict[str, object], snapshot: dict[str, object]) -> tuple[LimitRow, bool]:
    if budget:
        entitlement = _number(budget.get("entitlement"))
        unlimited = budget.get("unlimited") is True
        overage = budget.get("overageAllowedWhenExhausted")
        permitted = budget.get("usageAllowedWhenExhausted")
        remaining = _percent(budget.get("remainingPercentage"))
        reset = _number(budget.get("resetAtEpochMs"))
        estimated = budget.get("resetEstimated")
    else:
        entitlement = _number(snapshot.get("entitlementRequests"))
        unlimited = snapshot.get("isUnlimitedEntitlement") is True
        overage = snapshot.get("overageAllowedWithExhaustedQuota")
        permitted = snapshot.get("usageAllowedWithExhaustedQuota")
        remaining = _percent(snapshot.get("remainingPercentage"))
        reset = _number(snapshot.get("resetDateEpochMs"))
        estimated = snapshot.get("resetDateEstimated")
    if unlimited or entitlement == -1:
        return _row(name, None, None, status="unlimited"), False
    known_entitlement = entitlement is not None and entitlement > 0
    status = "unknown"
    if overage is True:
        status = "overage enabled"
    elif permitted is True:
        status = "usage allowed"
    elif not known_entitlement:
        status = "entitlement unknown"
    elif estimated is True:
        status = "reset estimated"
    used = 100 - remaining if known_entitlement and remaining is not None else None
    row = _row(name, used, reset / 1000 if reset is not None and estimated is not True else None, status=status)
    return row, used == 100 and overage is False and permitted is False


def _claude(data: dict[str, object]) -> Measurement:
    reason = data.get("error")
    if reason == "check throttled":
        retry_at = _number(data.get("retry_at"))
        raise ThrottledError(float(retry_at) if retry_at is not None else None)
    if isinstance(reason, str) and reason in (
        "check timed out",
        "check failed",
        "check unauthorized",
        "check access denied",
        "check offline",
        "account identity unavailable",
        "account login expired",
        "no limit readout",
    ):
        raise ProbeError(reason)
    windows = data.get("windows")
    if not isinstance(windows, list) or not windows:
        raise ProbeError("no limit readout")
    checked_at = time.time()
    rows = []
    blocks: dict[str | None, datetime] = {}
    for index, value in enumerate(windows, 1):
        window = _object(value)
        name = window.get("name")
        if not isinstance(name, str):
            raise ProbeError("check failed")
        label = name if name in CLAUDE_WINDOWS else f"window {index}"
        used = _percent(window.get("percent"))
        group = window.get("group")
        model = window.get("model")
        valid_group = group if isinstance(group, str) and group in CLAUDE_GROUPS else None
        valid_model = model if isinstance(model, str) and CLAUDE_MODEL.fullmatch(model) else None
        scope = "/".join(part for part in (valid_group, valid_model) if part) or None
        row = _row(label, used, window.get("reset_at")).model_copy(update={"limit_id": scope})
        rows.append(row)
        if used == 100:
            if window.get("account_wide") is True:
                _keep_block(blocks, None, row.reset_at)
            else:
                scoped_model = model if isinstance(model, str) else {"seven_day_sonnet": "sonnet", "seven_day_opus": "opus"}.get(name)
                if scoped_model:
                    _keep_block(blocks, scoped_model, row.reset_at)
    return Measurement(rows, checked_at, blocks)


# Run one exchange with an already selected command and account environment.
def probe(tool: str, command: AccountCommand, cwd: Path, deadline: float) -> Measurement:
    if tool == "claude":
        return _claude(read_usage(command.set_env.get("CLAUDE_CONFIG_DIR", ""), deadline))
    config_variable = {"codex": "CODEX_HOME", "copilot": "COPILOT_HOME"}[tool]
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
    started = time.monotonic()
    measurement = None
    try:
        with open_stdio(words, environment, cwd, deadline, framed=tool == "copilot", wait_for_exit=wait_for_exit, unreachable_exit_code=unreachable_exit_code) as pipe:
            if tool == "claude":
                measurement = _claude(pipe.receive())
            elif tool == "copilot":
                measurement = _copilot(pipe, started)
            else:
                measurement = _codex(pipe)
    except (subprocess.TimeoutExpired, OSError) as error:
        if tool != "copilot" or measurement is None:
            if isinstance(error, subprocess.TimeoutExpired):
                if tool == "copilot":
                    raise _copilot_timeout("process cleanup", started) from None
                raise ProbeError("check timed out") from None
            raise ProbeError("check failed") from None
    except ProbeError as error:
        if tool == "copilot" and error.reason == "check timed out":
            raise _copilot_timeout("auth", started) from None
        raise
    if tool != "copilot" and time.monotonic() >= deadline:
        raise ProbeError("check timed out")
    if measurement is None or not measurement.rows:
        raise ProbeError("no limit readout")
    return measurement
