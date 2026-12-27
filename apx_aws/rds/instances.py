"""RDS calls on one instance, AWS errors turned into `DatabaseProviderError` without the password."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from action_platform.database_provider import DatabaseProviderError, DatabaseSpec
from botocore.exceptions import BotoCoreError, ClientError

from apx_aws.rds.naming import tags_of
from apx_aws.rds.settings import RdsSettings
from apx_aws.rds.state import groups_of

NOT_FOUND = {"DBInstanceNotFound", "DBInstanceNotFoundFault"}
EXISTS = {"DBInstanceAlreadyExists", "DBInstanceAlreadyExistsFault"}
DENIED = {"AccessDenied", "AccessDeniedException", "UnauthorizedOperation"}
RECONNECT = (
    "press Connect AWS again on the connection, which updates what its role may do"
)
STORAGE_GB = 20
ATTEMPTS = 24
INTERVAL = 5
log = logging.getLogger(__name__)


def code_of(error: Exception) -> str:
    response = getattr(error, "response", None) or {}

    return str((response.get("Error") or {}).get("Code") or "")


def failure(action: str, name: str, error: Exception) -> DatabaseProviderError:
    response = getattr(error, "response", None) or {}
    message = (response.get("Error") or {}).get("Message") or ""
    code = code_of(error) or type(error).__name__
    text = f"{action} {name}: {code} {message}".strip()

    return DatabaseProviderError(f"{text}: {RECONNECT}" if code in DENIED else text)


@dataclass(frozen=True)
class Move:
    """The security groups an instance is moved to before it is deleted, none when it already left its own, and the ones it gets back when it is not."""

    away: tuple[str, ...]
    back: tuple[str, ...]


class Instances:
    def __init__(self, rds: Any, sleep: Callable[[float], None] = time.sleep) -> None:
        self.rds = rds
        self.sleep = sleep

    def find(self, name: str) -> dict[str, Any] | None:
        try:
            answer = self.rds.describe_db_instances(DBInstanceIdentifier=name)
        except (BotoCoreError, ClientError) as e:
            if code_of(e) in NOT_FOUND:
                return None

            raise failure("DescribeDBInstances", name, e) from e

        found = answer.get("DBInstances") or []

        return found[0] if found else None

    def create(
        self, name: str, spec: DatabaseSpec, settings: RdsSettings
    ) -> dict[str, Any] | None:
        """The new instance; None when another call created it first."""
        placement: dict[str, Any] = {}

        if settings.subnet_group:
            placement["DBSubnetGroupName"] = settings.subnet_group

        if settings.security_groups:
            placement["VpcSecurityGroupIds"] = list(settings.security_groups)

        try:
            answer = self.rds.create_db_instance(
                DBInstanceIdentifier=name,
                DBInstanceClass=settings.instance_class,
                Engine=spec.engine,
                EngineVersion=spec.version,
                DBName=spec.name,
                MasterUsername=spec.username,
                MasterUserPassword=spec.password,
                AllocatedStorage=STORAGE_GB,
                StorageType="gp3",
                StorageEncrypted=True,
                DeletionProtection=True,
                PubliclyAccessible=spec.access == "public",
                CopyTagsToSnapshot=True,
                Tags=[{"Key": k, "Value": v} for k, v in tags_of(spec, name).items()],
                **placement,
            )
        except (BotoCoreError, ClientError) as e:
            if code_of(e) in EXISTS:
                return None

            raise failure("CreateDBInstance", name, e) from e

        return answer["DBInstance"]

    def delete(self, name: str, protected: bool, move: Move | None = None) -> str:
        """Delete the instance after a final snapshot and answer the snapshot's name; an instance RDS keeps is protected again, in the groups it had."""
        away = move.away if move else ()

        try:
            if protected or away:
                self._protect(name, False, away)
                self._wait_unprotected(name, away)

            return self._delete(name)
        except DatabaseProviderError:
            self._protect_again(name, move.back if move else ())
            raise

    def _delete(self, name: str) -> str:
        snapshot = f"{name}-final-{datetime.now(timezone.utc):%Y%m%d%H%M%S}"

        try:
            self.rds.delete_db_instance(
                DBInstanceIdentifier=name,
                SkipFinalSnapshot=False,
                FinalDBSnapshotIdentifier=snapshot,
            )
        except (BotoCoreError, ClientError) as e:
            raise failure("DeleteDBInstance", name, e) from e

        return snapshot

    def _protect(self, name: str, on: bool, groups: tuple[str, ...]) -> None:
        moved = {"VpcSecurityGroupIds": list(groups)} if groups else {}

        try:
            self.rds.modify_db_instance(
                DBInstanceIdentifier=name,
                DeletionProtection=on,
                ApplyImmediately=True,
                **moved,
            )
        except (BotoCoreError, ClientError) as e:
            raise failure("ModifyDBInstance", name, e) from e

    def _protect_again(self, name: str, groups: tuple[str, ...]) -> None:
        try:
            self._protect(name, True, groups)
        except DatabaseProviderError as e:
            log.warning(
                "%s may be left without deletion protection or its security groups: %s",
                name,
                e,
            )

    def _wait_unprotected(self, name: str, groups: tuple[str, ...]) -> None:
        for _ in range(ATTEMPTS):
            found = self.find(name) or {}

            if (
                not found.get("DeletionProtection")
                and found.get("DBInstanceStatus") == "available"
                and (not groups or set(groups_of(found)) == set(groups))
            ):
                return

            self.sleep(INTERVAL)

        raise DatabaseProviderError(
            f"{name} did not leave deletion protection in {ATTEMPTS * INTERVAL} seconds: delete it again"
        )
