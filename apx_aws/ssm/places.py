"""The two places an `aws-ssm` connection reaches: the organization's own role and path, and the ones of a connect stack made before, which keeps the values written there readable."""

from __future__ import annotations

from dataclasses import dataclass

from action_platform.core.secrets import Identity

from apx_aws.shared.account.session import grant_of
from apx_aws.shared.naming.grants import SSM, Grant
from apx_aws.shared.naming.installation import account_behind
from apx_aws.ssm.paths import root_of
from apx_aws.ssm.session import AssumedRole, MakeClient, RoleRefused
from apx_aws.ssm.settings import SsmSettings
from apx_aws.ssm.store import ParameterStore


@dataclass(frozen=True)
class Place:
    store: ParameterStore
    root: str
    role: AssumedRole


class Places:
    """`primary` is where values are written; `before` is where ones written before may still sit, None when there is nowhere else to look."""

    def __init__(
        self,
        settings: SsmSettings,
        identity: Identity | None,
        make: MakeClient,
        legacy: AssumedRole,
    ) -> None:
        self.settings = settings
        self.identity = identity
        self.make = make
        self.legacy = legacy
        self._primary: Place | None = None
        self._before: Place | None = None
        self._looked = False

    @property
    def primary(self) -> Place:
        if self._primary is None:
            self._primary = self._open_primary()

        return self._primary

    @property
    def before(self) -> Place | None:
        if not self._looked:
            self._before = self._open_before()
            self._looked = True

        return self._before

    def _grant(self) -> Grant | None:
        if self.identity is None or not account_behind(self.settings.role):
            return None

        return grant_of(SSM, self.legacy.token())

    def _open_legacy(self) -> Place:
        store = ParameterStore(self.legacy.client("ssm"), self.settings.tier)

        return Place(store, root_of(self.legacy.role), self.legacy)

    def _open_primary(self) -> Place:
        grant = self._grant()

        if grant is None:
            return self._open_legacy()

        arn = grant.arn(account_behind(self.settings.role))
        role = AssumedRole(self.settings, self.identity, self.make, lambda _: (arn,))

        try:
            store = ParameterStore(role.client("ssm"), self.settings.tier)
        except RoleRefused as refused:
            if not refused.denied:
                raise

            try:
                return self._open_legacy()
            except RoleRefused as older:
                raise RoleRefused(f"{older}; {refused}", older.denied) from older

        return Place(store, f"/{grant.root}", role)

    def _open_before(self) -> Place | None:
        if self.primary.role is self.legacy:
            return None

        try:
            return self._open_legacy()
        except RoleRefused as refused:
            if not refused.denied:
                raise

            return None
