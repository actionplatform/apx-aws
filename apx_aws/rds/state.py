"""How an RDS instance status reads as a database state."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from action_platform.database_provider import DatabaseInfo, DatabaseState

DELETING = "deleting"
READY = {
    "available",
    "backing-up",
    "configuring-enhanced-monitoring",
    "configuring-iam-database-auth",
    "configuring-log-exports",
    "modifying",
    "storage-initialization",
    "storage-optimization",
}
BROKEN = {
    "delete-precheck",
    DELETING,
    "failed",
    "inaccessible-encryption-credentials",
    "inaccessible-encryption-credentials-recoverable",
    "insufficient-capacity",
    "restore-error",
    "stopped",
    "stopping",
    "storage-full",
    "upgrade-failed",
}


def state_of(status: str, host: str) -> DatabaseState:
    if status in BROKEN or status.startswith("incompatible-"):
        return "error"

    return "ready" if status in READY and host else "pending"


def info_of(found: Mapping[str, Any]) -> DatabaseInfo:
    status = str(found.get("DBInstanceStatus") or "creating")
    endpoint = found.get("Endpoint") or {}
    host = str(endpoint.get("Address") or "")
    state = state_of(status, host)

    return DatabaseInfo(
        external_ref=str(found["DBInstanceIdentifier"]),
        state=state,
        host=host,
        port=int(endpoint.get("Port") or 5432),
        tls=True,
        detail="" if state == "ready" else f"RDS says {status}",
    )
