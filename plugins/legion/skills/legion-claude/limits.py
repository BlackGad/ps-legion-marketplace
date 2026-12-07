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
from contextlib import closing
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from legion.services.limits.limit_probes._shared import Measurement
    from legion.services.limits.limit_probes._stdio import Stdio

CONFIG_ENV = "CLAUDE_CONFIG_DIR"
ARGUMENTS = ("-I", __file__)
FRAMED = False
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
                    return {"status": 429, "retryAfter": response.getheader("Retry-After")}
                if response.status != 200:
                    return {"status": response.status}
                body = response.read(MAX_BODY + 1)
    except TimeoutError:
        return {"error": "check timed out"}
    except OSError:
        return {"error": "check offline"}
    except http.client.HTTPException:
        return {"error": "check failed"}
    try:
        if len(body) <= MAX_BODY:
            return {"status": 200, "body": body.decode("utf-8")}
    except UnicodeDecodeError:
        return {"error": "check failed"}
    return {"error": "no limit readout"}


def read_usage(config: str, deadline: float) -> dict[str, object]:
    if not config:
        return {"error": "account identity unavailable"}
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


CLAUDE_WINDOWS = {"five_hour", "seven_day", "seven_day_sonnet", "seven_day_opus", "seven_day_oauth_apps", "seven_day_cowork", "session", "weekly", "weekly_scoped", "daily"}
CLAUDE_GROUPS = {"account", "model", "organization", "subscription", "weekly", "workspace"}
CLAUDE_MODEL = re.compile(r"(?:claude-)?(?:opus|sonnet|haiku|fable)(?:-[0-9]{1,2}){0,2}(?:-[0-9]{8})?")


def probe_guest(_program: str, seconds: float) -> None:
    os.execv("/usr/bin/timeout", ["timeout", "--signal=KILL", f"{seconds:.6f}s", sys.executable, *ARGUMENTS])  # noqa: S606 - The guest runs this packaged script.


def _usage(data: dict[str, object]) -> dict[str, object]:
    # The guest returns quota JSON without importing the host's Python dependencies.
    from legion.services.limits.limit_probes._shared import object_fields, response_error  # noqa: PLC0415
    from legion.services.limits.limit_probes._stdio import ProbeError  # noqa: PLC0415

    if "status" in data and data["status"] != 200:
        response_error(data)
    reason = data.get("error")
    if reason is not None:
        if isinstance(reason, str) and reason in ("account identity unavailable", "account login expired", "check access denied", "check offline", "check timed out", "no limit readout"):
            raise ProbeError(reason)
        raise ProbeError("check failed")
    body = data.get("body")
    if data.get("status") != 200 or not isinstance(body, str):
        raise ProbeError("check failed")
    try:
        return object_fields(json.loads(body, parse_float=Decimal))
    except (ArithmeticError, RecursionError, ValueError):
        raise ProbeError("check failed") from None


def measurement(data: dict[str, object]) -> Measurement:
    from legion.services.limits.limit_probes._shared import Measurement, keep_block, object_fields, percent, row_for  # noqa: PLC0415
    from legion.services.limits.limit_probes._stdio import ProbeError  # noqa: PLC0415

    usage = _usage(data)
    checked_at = time.time()
    rows = []
    blocks: dict[str | None, datetime] = {}
    seen: set[tuple[str, str | None, str | None]] = set()

    def add(name: str, used_value: object, reset: object, *, group: str | None = None, model: str | None = None, account_wide: bool = False) -> None:
        key = (name, None if group == "account" and model is None else group, model)
        if key in seen:
            return
        seen.add(key)
        label = name if name in CLAUDE_WINDOWS else f"window {len(rows) + 1}"
        valid_group = group if group in CLAUDE_GROUPS else None
        valid_model = model if model and CLAUDE_MODEL.fullmatch(model) else None
        scope = "/".join(part for part in (valid_group, valid_model) if part) or None
        used = percent(used_value)
        row = row_for(label, used, reset if isinstance(reset, str) else None).model_copy(update={"limit_id": scope})
        rows.append(row)
        if used == 100:
            if account_wide:
                keep_block(blocks, None, row.reset_at)
            elif scoped_model := model or {"seven_day_sonnet": "sonnet", "seven_day_opus": "opus"}.get(name):
                keep_block(blocks, scoped_model, row.reset_at)

    for name, value in usage.items():
        if re.fullmatch(r"(?:five_hour|seven_day)(?:_[a-z0-9_]{1,40})?", name):
            window = object_fields(value)
            add(name, window.get("utilization"), window.get("resets_at"), account_wide=name in ("five_hour", "seven_day"))

    limits = usage.get("limits")
    if isinstance(limits, list):
        for value in limits:
            window = object_fields(value)
            if kind := _id(window.get("kind")):
                model = _id(window.get("model", window.get("model_scope")))
                if model is None:
                    details = object_fields(object_fields(window.get("scope")).get("model"))
                    display_name = details.get("display_name")
                    if isinstance(display_name, str):
                        model = _id(display_name.lower().replace(" ", "-"))
                group = _id(window.get("group"))
                add(kind, window.get("percent"), window.get("resets_at"), group=group, model=model, account_wide=group == "account" and model is None)
    if not rows:
        raise ProbeError("no limit readout")
    return Measurement(rows, checked_at, blocks)


def read_pipe(pipe: Stdio) -> Measurement:
    return measurement(pipe.receive())


if __name__ == "__main__":
    outcome = read_usage(os.environ.get(CONFIG_ENV, ""), time.monotonic() + 5)
    sys.stdout.buffer.write(json.dumps(outcome, ensure_ascii=False).encode("utf-8") + b"\n")
