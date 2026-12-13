"""Whether an `aws-ssm` connection works: assume its role, then write, read back and delete a throw-away parameter, one step each."""

from __future__ import annotations

import secrets
from collections.abc import Callable

from action_platform.core.secrets import BackendCheck, SecretBackendError
from action_platform.core.secrets.backend import CheckStatus
from action_platform.providers.secrets.aws_ssm.paths import ROOT
from action_platform.providers.secrets.aws_ssm.session import AssumedRole
from action_platform.providers.secrets.aws_ssm.store import ParameterStore

REFUSED = ("AccessDenied", "not authorized", "does not trust", "UnrecognizedClient")


def probe_name() -> str:
    return f"{ROOT}/_check/{secrets.token_hex(8)}"


class ConnectionCheck:
    def __init__(
        self,
        role: AssumedRole,
        tier: str,
        name: Callable[[], str] = probe_name,
    ) -> None:
        self.role = role
        self.tier = tier
        self.name = name
        self.steps: list[tuple[str, bool]] = []

    def run(self) -> BackendCheck:
        name = self.name()
        value = secrets.token_hex(16)

        try:
            store = ParameterStore(self._step("assume role", self._ssm), self.tier)
            self._step("write", lambda: store.put(name, value))
            read = self._step("read", lambda: store.get(name))

            if read != value:
                self.steps[-1] = ("read", False)

            self._step("delete", lambda: store.delete(name))
        except SecretBackendError as e:
            text = str(e)
            status: CheckStatus = (
                "unauthorized" if any(m in text for m in REFUSED) else "error"
            )

            return self._answer(status, text)

        if read != value:
            return self._answer("error", f"{name} read back a different value")

        return self._answer(
            "connected", f"wrote, read and deleted {name} as {self.role.settings.role}"
        )

    def _ssm(self) -> object:
        return self.role.client("ssm")

    def _step(self, label: str, run: Callable[[], object]) -> object:
        try:
            found = run()
        except SecretBackendError:
            self.steps.append((label, False))
            raise

        self.steps.append((label, True))

        return found

    def _answer(self, status: CheckStatus, detail: str) -> BackendCheck:
        return BackendCheck(status, detail, list(self.steps))
