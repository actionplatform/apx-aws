"""How an RDS instance reads as a database: its status as a state, and the network a private one is in."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from action_platform.abc.network import Network
from action_platform.database_provider import DatabaseInfo, DatabaseState

DELETING = "deleting"
KIND = "aws-vpc"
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


def groups_of(found: Mapping[str, Any]) -> tuple[str, ...]:
    """The security groups the instance is in, one that is still leaving it included."""
    return tuple(
        str(group["VpcSecurityGroupId"])
        for group in found.get("VpcSecurityGroups") or []
    )


def network_of(found: Mapping[str, Any], region: str) -> Network | None:
    """The VPC a workload joins to reach a private instance; None for a public one or while RDS does not name it."""
    if found.get("PubliclyAccessible"):
        return None

    placed = (found.get("DBSubnetGroup") or {}).get("Subnets") or []
    subnets = tuple(str(subnet["SubnetIdentifier"]) for subnet in placed)
    groups = groups_of(found)

    return Network(KIND, region, subnets, groups) if subnets and groups else None


def info_of(found: Mapping[str, Any], region: str) -> DatabaseInfo:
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
        network=network_of(found, region),
    )
