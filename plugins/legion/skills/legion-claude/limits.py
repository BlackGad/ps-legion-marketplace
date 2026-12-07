# The HTTP reader also runs in the Contained image with standard-library dependencies.
from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import ssl
import stat
import subprocess
import sys
import time
from contextlib import closing, suppress
from datetime import UTC, datetime
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Thread

from typing import TYPE_CHECKING

from legion.core._retry_after import retry_after_time

if TYPE_CHECKING:
    from legion.services.limits.limit_probes._shared import Measurement
    from legion.services.limits.limit_probes._stdio import Stdio

CONFIG_ENV = "CLAUDE_CONFIG_DIR"
ARGUMENTS: tuple[str, ...] = ()
MAX_BODY = 64 * 1024


def _credentials(config: str, deadline: float) -> object:
    if sys.platform == "darwin":
        suffix = hashlib.sha256(config.encode()).hexdigest()[:8]
        result = subprocess.run(  # noqa: S603 - A fixed Keychain command receives a service name.
            ["/usr/bin/security", "find-generic-password", "-s", f"Claude Code-credentials-{suffix}", "-w"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=max(0, deadline - time.monotonic()),
            check=False,
        )
        if result.returncode == 0:
            return json.loads(result.stdout) if len(result.stdout) <= MAX_BODY else None
    file = Path(config) / ".credentials.json"
    if not stat.S_ISREG(file.lstat().st_mode):
        return None
    with file.open("rb") as source:
        data = source.read(MAX_BODY + 1)
    return json.loads(data) if len(data) <= MAX_BODY else None


def _id(value: object) -> str | None:
    return value if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}", value) else None


def _window(name: str, percent: object, reset: object, *, account_wide: bool = False, group: str | None = None, model: str | None = None) -> dict[str, object]:
    reset_at = None
    if isinstance(reset, str):
        with suppress(ValueError, OverflowError):
            parsed = datetime.fromisoformat(reset)
            if parsed.tzinfo is not None:
                reset_at = parsed.astimezone(UTC).isoformat()
    used = percent if isinstance(percent, (int, float)) and not isinstance(percent, bool) and 0 <= percent <= 100 else None
    return {"name": name, "group": group, "percent": used, "reset_at": reset_at, "account_wide": account_wide, "model": model}


def _windows(data: object) -> list[dict[str, object]]:
    if not isinstance(data, dict):
        return []
    windows = []
    scopes: set[tuple[str, str | None, str | None]] = set()
    for name, entry in data.items():
        if re.fullmatch(r"(?:five_hour|seven_day)(?:_[a-z0-9_]{1,40})?", name):
            window = entry if isinstance(entry, dict) else {}
            windows.append(_window(name, window.get("utilization"), window.get("resets_at"), account_wide=name in ("five_hour", "seven_day")))
            scopes.add((name, None, None))
    limits = data.get("limits")
    if isinstance(limits, list):
        for entry in limits:
            if isinstance(entry, dict) and (kind := _id(entry.get("kind"))):
                group = _id(entry.get("group"))
                model = _id(entry.get("model", entry.get("model_scope")))
                scope = entry.get("scope")
                if model is None and isinstance(scope, dict) and isinstance(details := scope.get("model"), dict):
                    display_name = details.get("display_name")
                    if isinstance(display_name, str):
                        model = _id(display_name.lower().replace(" ", "-"))
                key = (kind, None if group == "account" and model is None else group, model)
                if key in scopes:
                    continue
                scopes.add(key)
                # Claude Code displays limits[].percent as utilization (percent used).
                windows.append(_window(kind, entry.get("percent"), entry.get("resets_at"), group=group, model=model))
    return windows


def _request(token: str, deadline: float) -> dict[str, object]:
    try:
        # Use certificate verification without inheriting TLS key logging. HTTPSConnection never follows redirects.
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_default_certs()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return {"error": "check timed out"}
        with closing(http.client.HTTPSConnection("api.anthropic.com", timeout=remaining, context=context)) as connection:
            connection.request(
                "GET",
                "/api/oauth/usage?skip_spend=1",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                    "anthropic-beta": "oauth-2025-04-20",
                    "Cache-Control": "no-cache",
                },
            )
            with closing(connection.getresponse()) as response:
                if response.status == 429:
                    retry_at = retry_after_time(response.getheader("Retry-After") or "", time.time())
                    return {"error": "check throttled", "retry_at": retry_at}
                if response.status != 200:
                    return {"error": {401: "check unauthorized", 403: "check access denied"}.get(response.status, "check failed")}
                body = response.read(MAX_BODY + 1)
    except TimeoutError:
        return {"error": "check timed out"}
    except OSError:
        return {"error": "check offline"}
    except http.client.HTTPException:
        return {"error": "check failed"}
    try:
        if len(body) <= MAX_BODY and (windows := _windows(json.loads(body))):
            return {"windows": windows}
    except (RecursionError, ValueError):
        return {"error": "check failed"}
    return {"error": "no limit readout"}


def _read(config: str, deadline: float) -> dict[str, object]:
    try:
        credentials = _credentials(config, deadline)
    except subprocess.TimeoutExpired:
        return {"error": "check timed out"}
    except (OSError, RecursionError, ValueError):
        return {"error": "account identity unavailable"}
    login = credentials.get("claudeAiOauth") if isinstance(credentials, dict) else None
    token = login.get("accessToken") if isinstance(login, dict) else None
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", token):
        return {"error": "account identity unavailable"}
    assert isinstance(login, dict)
    expiry = login.get("expiresAt")
    if isinstance(expiry, (int, float)) and not isinstance(expiry, bool) and expiry <= time.time() * 1000:
        return {"error": "account login expired"}
    scopes = login.get("scopes")
    if scopes is not None and (not isinstance(scopes, list) or "user:profile" not in scopes):
        return {"error": "check access denied"}
    return _request(token, deadline)


def read_usage(config: str, deadline: float) -> dict[str, object]:
    # A socket timeout does not bound DNS or a slow sequence of reads. The caller has one deadline.
    if not config:
        return {"error": "account identity unavailable"}
    result: SimpleQueue[dict[str, object]] = SimpleQueue()
    if time.monotonic() < deadline:
        Thread(target=lambda: result.put(_read(config, deadline)), daemon=True).start()
        with suppress(Empty):
            reply = result.get(timeout=max(0, deadline - time.monotonic()))
            if time.monotonic() < deadline:
                return reply
    return {"error": "check timed out"}


CLAUDE_WINDOWS = {"five_hour", "seven_day", "seven_day_sonnet", "seven_day_opus", "seven_day_oauth_apps", "seven_day_cowork", "session", "weekly", "weekly_scoped", "daily"}
CLAUDE_GROUPS = {"account", "model", "organization", "subscription", "weekly", "workspace"}
CLAUDE_MODEL = re.compile(r"(?:claude-)?(?:opus|sonnet|haiku|fable)(?:-[0-9]{1,2}){0,2}(?:-[0-9]{8})?")


def probe_guest(_program: str, seconds: float) -> None:
    print(json.dumps(read_usage(os.environ.get(CONFIG_ENV, ""), time.monotonic() + seconds)))


def measurement(data: dict[str, object]) -> Measurement:
    # The guest returns quota JSON without importing the host's Python dependencies.
    from legion.services.limits.limit_probes._shared import Measurement, ThrottledError, keep_block, number, object_fields, percent, row_for  # noqa: PLC0415
    from legion.services.limits.limit_probes._stdio import ProbeError  # noqa: PLC0415

    reason = data.get("error")
    if reason == "check throttled":
        retry_at = number(data.get("retry_at"))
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
        window = object_fields(value)
        name = window.get("name")
        if not isinstance(name, str):
            raise ProbeError("check failed")
        label = name if name in CLAUDE_WINDOWS else f"window {index}"
        used = percent(window.get("percent"))
        group = window.get("group")
        model = window.get("model")
        valid_group = group if isinstance(group, str) and group in CLAUDE_GROUPS else None
        valid_model = model if isinstance(model, str) and CLAUDE_MODEL.fullmatch(model) else None
        scope = "/".join(part for part in (valid_group, valid_model) if part) or None
        row = row_for(label, used, window.get("reset_at")).model_copy(update={"limit_id": scope})
        rows.append(row)
        if used == 100:
            if window.get("account_wide") is True:
                keep_block(blocks, None, row.reset_at)
            else:
                scoped_model = model if isinstance(model, str) else {"seven_day_sonnet": "sonnet", "seven_day_opus": "opus"}.get(name)
                if scoped_model:
                    keep_block(blocks, scoped_model, row.reset_at)
    return Measurement(rows, checked_at, blocks)


def read_pipe(pipe: Stdio, _started: float) -> Measurement:
    return measurement(pipe.receive())
