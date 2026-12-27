"""`aws-rds`: each database is its own Amazon RDS for PostgreSQL instance, in the account of the connection's role."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Mapping
from typing import Any

from action_platform.database_provider import (
    Access,
    DatabaseInfo,
    DatabaseProvider,
    DatabaseProviderError,
    DatabaseSpec,
    Step,
)

from apx_aws.rds.check import ConnectionCheck
from apx_aws.rds.connect import DATABASE_OPTIONS, OPTIONS, PRIVATE_OPTIONS
from apx_aws.rds.instances import Instances
from apx_aws.rds.naming import identifier_of, tags_of
from apx_aws.rds.session import AssumedRole, Identity, MakeClient, boto3_client
from apx_aws.rds.settings import RdsSettings
from apx_aws.rds.state import DELETING, info_of
from apx_aws.shared.naming.labels import MANAGED_BY, TAG

VERSION = re.compile(r"(\d+)(\.\d+)?")
FORCED_TLS = 15
PASSWORD = re.compile(r"[!-~]{8,128}")
UNUSABLE = set("/\"@'")
NO_SNAPSHOT = {"failed", "incompatible-network", "incompatible-restore"}
log = logging.getLogger(__name__)


class RdsProvider(DatabaseProvider):
    slug = "aws-rds"
    name = "Amazon RDS"
    options = OPTIONS
    database_options = DATABASE_OPTIONS
    private_options = PRIVATE_OPTIONS

    def __init__(
        self,
        settings: Mapping[str, str],
        identity: Identity | None = None,
        make: MakeClient = boto3_client,
    ) -> None:
        super().__init__(settings)
        self.config = RdsSettings.parse(self.settings)
        self.role = AssumedRole(self.config, identity, make)
        self.sleep = time.sleep

    def validate(self, access: Access, options: Mapping[str, str]) -> None:
        self._parsed(options)

    def settings_of(self, spec: DatabaseSpec) -> RdsSettings:
        """The database's own options; one created before it kept any reads them from the connection."""
        return self._parsed(spec.options)

    def instances_of(self, spec: DatabaseSpec) -> Instances:
        region = self.settings_of(spec).region

        return Instances(self.role.client("rds", region), self.sleep)

    def _parsed(self, options: Mapping[str, str]) -> RdsSettings:
        return RdsSettings.parse({**self.settings, **options})

    def check(self) -> list[Step]:
        return ConnectionCheck(self.role).run()

    def ensure(self, spec: DatabaseSpec) -> DatabaseInfo:
        if spec.external_ref:
            return self.status(spec)

        creatable(spec)
        name = self.name_of(spec)
        instances = self.instances_of(spec)
        found = instances.find(name)

        if found is None:
            created = instances.create(name, spec, self.settings_of(spec))

            if created is not None:
                return info_of(created)

            found = instances.find(name)

        if found is None:
            raise DatabaseProviderError(
                f"{name} is being created by another call: try again"
            )

        adoptable(found, spec, name)

        return info_of(found)

    def status(self, spec: DatabaseSpec) -> DatabaseInfo:
        name = self.name_of(spec)
        found = self.instances_of(spec).find(name)

        if found is None:
            return DatabaseInfo(
                name, "error", tls=True, detail=f"RDS has no instance {name}"
            )

        return info_of(found)

    def delete(self, spec: DatabaseSpec) -> None:
        name = self.name_of(spec)
        instances = self.instances_of(spec)
        found = instances.find(name)
        status = (found or {}).get("DBInstanceStatus")

        if found is None or status == DELETING:
            return

        if spec.external_ref:
            managed(found, name)
        else:
            owned(found, spec, name)

        if status in NO_SNAPSHOT:
            raise DatabaseProviderError(
                f"{name} is {status}, so RDS cannot take its final snapshot: "
                "delete it in the AWS console, which loses its data"
            )

        if status == "creating":
            raise DatabaseProviderError(
                f"{name} is still being created: delete it when it is ready"
            )

        snapshot = instances.delete(name, bool(found.get("DeletionProtection")))
        log.info(
            "%s is being deleted; its data stays in the snapshot %s", name, snapshot
        )

    def name_of(self, spec: DatabaseSpec) -> str:
        return spec.external_ref or identifier_of(spec, self.role.key)


def creatable(spec: DatabaseSpec) -> None:
    """Refuse, before any call, what RDS would refuse or would create without required TLS."""
    if spec.engine != "postgres":
        raise DatabaseProviderError(f"aws-rds has no engine {spec.engine!r}: postgres")

    version = VERSION.fullmatch(spec.version)

    if version is None or int(version.group(1)) < FORCED_TLS:
        raise DatabaseProviderError(
            f"PostgreSQL {spec.version!r} is refused: RDS requires TLS by default "
            f"from version {FORCED_TLS} on"
        )

    if not PASSWORD.fullmatch(spec.password) or UNUSABLE & set(spec.password):
        raise DatabaseProviderError(
            "RDS takes a password of 8 to 128 printable ASCII characters without "
            "spaces, '/', '@' or quotes"
        )


def tags_in(found: Mapping[str, Any]) -> dict[str, str]:
    return {tag["Key"]: tag.get("Value", "") for tag in found.get("TagList") or []}


def managed(found: Mapping[str, Any], name: str) -> None:
    if tags_in(found).get(f"{TAG}:managed-by") != MANAGED_BY:
        raise DatabaseProviderError(f"{name} was not created by the platform")


def owned(found: Mapping[str, Any], spec: DatabaseSpec, name: str) -> None:
    tags = tags_in(found)

    if any(tags.get(key) != value for key, value in tags_of(spec, name).items()):
        raise DatabaseProviderError(
            f"{name} exists and its tags do not name this app and scope"
        )


def adoptable(found: Mapping[str, Any], spec: DatabaseSpec, name: str) -> None:
    """Whether an instance found under the name, without a reference to it, is the one `spec` asked for."""
    owned(found, spec, name)

    if found.get("DBInstanceStatus") == DELETING:
        raise DatabaseProviderError(
            f"{name} is being deleted: create the database again when it is gone"
        )

    held = (found.get("DBName"), found.get("MasterUsername"))

    if held != (spec.name, spec.username):
        raise DatabaseProviderError(
            f"{name} exists with another database name or username"
        )
