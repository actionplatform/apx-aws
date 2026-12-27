"""`aws-secrets-manager`: values as secrets in AWS Secrets Manager, in the account of the connection's role."""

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

from apx_aws.secrets_manager.check import ConnectionCheck
from apx_aws.secrets_manager.connect import OPTIONS
from apx_aws.secrets_manager.names import LAYOUT
from apx_aws.secrets_manager.settings import LIMIT, SecretsManagerSettings
from apx_aws.secrets_manager.store import SecretStore
from apx_aws.shared.account.session import grant_of
from apx_aws.shared.naming.grants import SECRETS_MANAGER, Grant
from apx_aws.shared.naming.installation import account_behind
from apx_aws.shared.secrets.layout import ref_of, tags_of
from apx_aws.shared.secrets.session import (
    AssumedRole,
    MakeClient,
    RoleRefused,
    boto3_client,
)


def current_of(stages: Mapping[str, Any]) -> str:
    return next((k for k, v in stages.items() if "AWSCURRENT" in v), "")


def metadata_of(
    ref: SecretRef, found: Mapping[str, Any], stages: str
) -> SecretMetadata:
    changed = found.get("LastChangedDate")

    return SecretMetadata(
        ref,
        current_of(found.get(stages) or {}),
        changed if isinstance(changed, datetime) else None,
    )


class SecretsManagerBackend(SecretBackend):
    slug = "aws-secrets-manager"
    name = "AWS Secrets Manager"
    options = OPTIONS
    connect_template: ClassVar[Path | None] = Path(__file__).with_name("connect.yaml")

    def __init__(
        self,
        settings: Mapping[str, str],
        identity: Identity | None = None,
        make: MakeClient = boto3_client,
    ) -> None:
        super().__init__(settings, identity)
        self.config = SecretsManagerSettings.parse(self.settings)
        self.role = AssumedRole(self.config, identity, make, self._roles)
        self._store: SecretStore | None = None

    @property
    def store(self) -> SecretStore:
        if self._store is None:
            self._store = SecretStore(self.role.client("secretsmanager"))

        return self._store

    @property
    def root(self) -> str:
        self.role.client("secretsmanager")

        return self._grant(self.role.token()).root

    def _grant(self, token: str) -> Grant:
        grant = grant_of(SECRETS_MANAGER, token)

        if grant is None:
            raise RoleRefused(
                "the platform's identity token names no issuer or organization"
            )

        return grant

    def _roles(self, token: str) -> tuple[str, ...]:
        """The organization's own role in the account the connection names, else the role it names."""
        account = account_behind(self.config.role)

        if not account:
            return (self.config.role,)

        return (self._grant(token).arn(account),)

    def name_of(self, ref: SecretRef) -> str:
        """The secret of `ref`, refused before any call when its name cannot be held."""
        LAYOUT.name_of(ref)

        return LAYOUT.name_of(ref, self.root)

    def put(self, ref: SecretRef, value: str) -> SecretMetadata:
        size = len(value.encode("utf-8"))

        if size > LIMIT:
            raise SecretBackendError(
                f"{ref.name} is {size} bytes; a secret holds {LIMIT}"
            )

        name = self.name_of(ref)

        return SecretMetadata(ref, self.store.put(name, value, tags_of(ref)))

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
        LAYOUT.prefix(app, scope)
        path = LAYOUT.prefix(app, scope, self.root)

        return [
            metadata_of(
                ref_of(str(found["Name"]), app, scope), found, "SecretVersionsToStages"
            )
            for found in self.store.under(path)
        ]

    def metadata(self, ref: SecretRef) -> SecretMetadata | None:
        name = self.name_of(ref)
        found = self.store.describe(name)

        if found is None:
            return None

        return metadata_of(ref, found, "VersionIdsToStages")

    def check(self) -> BackendCheck:
        return ConnectionCheck(self.role, lambda: self.root).run()
