from __future__ import annotations

import math
import re
import time
from contextlib import suppress
from datetime import UTC, datetime
from uuid import uuid4

from legion.services.limits._models import LimitRow
from legion.services.limits.limit_probes._shared import Measurement, identified, instant, keep_block, number, object_fields, percent, row_for, rpc
from legion.services.limits.limit_probes._stdio import ProbeError, Stdio

CONFIG_ENV = "COPILOT_HOME"
ARGUMENTS = ("--headless", "--no-auto-update", "--stdio")
FRAMED = True
COPILOT_BUDGETS = {"chat", "completions", "premium_interactions", "session", "weekly"}


def timeout(phase: str, started: float) -> ProbeError:
    return ProbeError(f"check timed out during Copilot {phase} ({time.monotonic() - started:.2f} s)")


def _copilot_rpc(pipe: Stdio, phase: str, started: float, request_id: int, method: str, params: dict[str, object]) -> dict[str, object]:
    try:
        return rpc(pipe, request_id, method, params)
    except ProbeError as error:
        if error.reason == "check timed out":
            raise timeout(phase, started) from None
        raise


def read_pipe(pipe: Stdio, started: float) -> Measurement:
    identity = _copilot_rpc(pipe, "auth", started, 1, "auth.getStatus", {})
    if identity.get("isAuthenticated") is not True or identity.get("authType") not in ("oauth", "user") or not identified(identity.get("login")):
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
            rpc(pipe, 4, "session.delete", session)


def _copilot_measurement(data: dict[str, object], requested_at: float, checked_at: float) -> Measurement:
    rows = []
    blocks: dict[str | None, datetime] = {}
    snapshots = object_fields(data.get("snapshots"))
    provider_quotas = data.get("providerQuotas")
    rolling_windows = dict.fromkeys(name for name in snapshots if name in ("session", "weekly"))
    # Copilot serializes refresh timestamps to milliseconds.
    refresh_start = math.floor(requested_at * 1000) / 1000
    for index, value in enumerate(provider_quotas if isinstance(provider_quotas, list) else [], 1):
        quota = object_fields(value)
        if object_fields(quota.get("provider")).get("kind") != "copilot":
            continue
        compatibility_key = quota.get("compatibilityKey")
        quota_id = quota.get("quotaId")
        name = quota_id if quota_id in ("session", "weekly") else compatibility_key or quota_id
        if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}", name):
            continue
        if name in ("session", "weekly"):
            rolling_windows.setdefault(name)
        observed = instant(quota.get("observedAt"))
        if (
            quota.get("observationKind") != "account_snapshot"
            or quota.get("acquisitionStatus") != "succeeded"
            or observed is None
            or not refresh_start <= observed.timestamp() <= checked_at
            or quota.get("quantityKind") != "authoritative_budget"
            or quota.get("unit") not in ("requests", "ai_credits", "tokens")
        ):
            continue
        snapshot = object_fields(snapshots.get(name)) if compatibility_key == name else {}
        label = name if name in COPILOT_BUDGETS else f"budget {index}"
        row, block = _copilot_budget(label, object_fields(quota.get("budgetMetadata")), snapshot)
        rows.append(row)
        if block:
            keep_block(blocks, None, row.reset_at)
    present = {row.window for row in rows}
    rows.extend(row_for(name, None, None) for name in rolling_windows if name not in present)
    return Measurement(rows, checked_at, blocks)


def _copilot_budget(name: str, budget: dict[str, object], snapshot: dict[str, object]) -> tuple[LimitRow, bool]:
    # In Copilot 1.0.121, session.quota.refresh returns SessionQuotaProjection. Its schema and native serializer
    # expose ProviderQuotaState.budgetMetadata and keyed SessionQuotaSnapshot entries with different entitlement fields.
    # The caller supplies a matching snapshot only after confirming the provider observation belongs to this refresh.
    if budget:
        entitlement = number(budget.get("entitlement"))
        unlimited = budget.get("unlimited") is True
        overage = budget.get("overageAllowedWhenExhausted")
        permitted = budget.get("usageAllowedWhenExhausted")
        remaining = percent(budget.get("remainingPercentage"))
        reset = number(budget.get("resetAtEpochMs"))
        estimated = budget.get("resetEstimated")
    else:
        entitlement = number(snapshot.get("entitlementRequests"))
        unlimited = snapshot.get("isUnlimitedEntitlement") is True
        overage = snapshot.get("overageAllowedWithExhaustedQuota")
        permitted = snapshot.get("usageAllowedWithExhaustedQuota")
        remaining = percent(snapshot.get("remainingPercentage"))
        reset = number(snapshot.get("resetDateEpochMs"))
        estimated = snapshot.get("resetDateEstimated")
    if unlimited or entitlement == -1:
        return row_for(name, None, None, status="unlimited"), False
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
    row = row_for(name, used, reset / 1000 if reset is not None and estimated is not True else None, status=status)
    return row, used == 100 and overage is False and permitted is False
