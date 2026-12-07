# This reader also runs in the Contained image, where only the standard library is available.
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
from email.utils import parsedate_to_datetime
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Thread

MAX_BODY = 64 * 1024


def retry_after_time(header: str, now: float) -> float | None:
    if header.isascii() and header.isdecimal() and len(header) < 12:
        return now + seconds if (seconds := int(header)) else None
    with suppress(OverflowError, OSError, ValueError):
        parsed = parsedate_to_datetime(header)
        if parsed.tzinfo is not None:
            return at if (at := parsed.timestamp()) > now else None
    return None


def _credentials(config: str, deadline: float) -> object:
    if sys.platform == "darwin":
        suffix = hashlib.sha256(config.encode()).hexdigest()[:8]
        result = subprocess.run(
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


if __name__ == "__main__":
    print(json.dumps(read_usage(os.environ.get("CLAUDE_CONFIG_DIR", ""), time.monotonic() + float(sys.argv[1]))))
