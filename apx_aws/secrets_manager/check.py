"""Whether an `aws-secrets-manager` connection works, probing a secret under `_check/` that is deleted at once."""

from __future__ import annotations

from collections.abc import Callable

from apx_aws.secrets_manager.store import SecretStore
from apx_aws.shared.secrets import check
from apx_aws.shared.secrets.session import AssumedRole


class ConnectionCheck(check.ConnectionCheck):
    def __init__(
        self,
        role: AssumedRole,
        place: Callable[[], str],
        name: Callable[[str], str] = check.probe_in,
    ) -> None:
        super().__init__(role, name)
        self.place = place

    def open(self) -> SecretStore:
        return SecretStore(self.role.client("secretsmanager"))

    def root(self) -> str:
        return self.place()

    def remove(self, store: check.Store, name: str) -> None:
        assert isinstance(store, SecretStore)
        store.delete(name, force=True)
