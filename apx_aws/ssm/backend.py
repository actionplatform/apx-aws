"""`aws-ssm`: values as `SecureString` parameters in AWS Systems Manager Parameter Store, in the account of the connection's role."""

from __future__ import annotations

import builtins
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any, ClassVar

from action_platform.core.secrets import (
    BackendCheck,
    Identity,
    SecretBackend,
    SecretBackendError,
    SecretMetadata,
    SecretRef,
)

from apx_aws.ssm import paths
from apx_aws.ssm.check import ConnectionCheck
from apx_aws.ssm.connect import OPTIONS
from apx_aws.ssm.session import (
    AssumedRole,
    MakeClient,
    boto3_client,
)
from apx_aws.ssm.settings import SsmSettings
from apx_aws.ssm.store import ParameterStore


def metadata_of(ref: SecretRef, found: Mapping[str, Any]) -> SecretMetadata:
    changed = found.get("LastModifiedDate")

    return SecretMetadata(
        ref,
        str(found.get("Version") or ""),
        changed if isinstance(changed, datetime) else None,
    )


class SsmBackend(SecretBackend):
    slug = "aws-ssm"
    name = "AWS SSM Parameter Store"
    options = OPTIONS
    connect_template: ClassVar[Path | None] = Path(__file__).with_name("connect.yaml")

    def __init__(
        self,
        settings: Mapping[str, str],
        identity: Identity | None = None,
        make: MakeClient = boto3_client,
    ) -> None:
        super().__init__(settings, identity)
        self.config = SsmSettings.parse(self.settings)
        self.role = AssumedRole(self.config, identity, make)
        self._store: ParameterStore | None = None

    @property
    def store(self) -> ParameterStore:
        if self._store is None:
            self._store = ParameterStore(self.role.client("ssm"), self.config.tier)

        return self._store

    def name_of(self, ref: SecretRef) -> str:
        """The parameter of `ref`, refused before any call when Parameter Store cannot hold its name; the role that answers decides its root."""
        paths.name_of(ref)

        return paths.name_of(ref, self.root)

    @property
    def root(self) -> str:
        self.role.client("ssm")

        return paths.root_of(self.role.role)

    def put(self, ref: SecretRef, value: str) -> SecretMetadata:
        size = len(value.encode("utf-8"))

        if size > self.config.limit:
            raise SecretBackendError(
                f"{ref.name} is {size} bytes; a {self.config.tier} parameter holds "
                f"{self.config.limit}: set the connection's tier to advanced for up to 8 KB"
            )

        name = self.name_of(ref)
        version = self.store.put(name, value, paths.tags_of(ref))

        return SecretMetadata(ref, str(version) if version else "")

    def get(self, ref: SecretRef) -> str:
        name = self.name_of(ref)
        value = self.store.get(name)

        if value is None:
            raise SecretBackendError(f"no value for {ref.name} in {ref.scope}")

        return value

    def delete(self, ref: SecretRef) -> None:
        name = self.name_of(ref)
        self.store.delete(name)

    def list(self, app: str, scope: str) -> builtins.list[SecretMetadata]:
        path = paths.prefix(app, scope, self.root)

        return [
            metadata_of(paths.ref_of(str(found["Name"]), app, scope), found)
            for found in self.store.under(path)
        ]

    def metadata(self, ref: SecretRef) -> SecretMetadata | None:
        name = self.name_of(ref)
        found = self.store.describe(name)

        return None if found is None else metadata_of(ref, found)

    def check(self) -> BackendCheck:
        return ConnectionCheck(self.role, self.config.tier).run()
