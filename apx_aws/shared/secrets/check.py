"""Whether a secrets connection works: assume its role, then write, read back and delete a throw-away value, one step each."""

from __future__ import annotations

import secrets
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Protocol

from action_platform.core.secrets import BackendCheck, SecretBackendError
from action_platform.core.secrets.backend import CheckStatus

from apx_aws.shared.secrets.session import AssumedRole

REFUSED = ("AccessDenied", "not authorized", "does not trust", "UnrecognizedClient")


class Store(Protocol):
    def put(self, name: str, value: str) -> object: ...

    def get(self, name: str) -> str | None: ...

    def delete(self, name: str) -> object: ...


def probe_in(root: str) -> str:
    return f"{root}/_check/{secrets.token_hex(8)}"


class ConnectionCheck(ABC):
    def __init__(self, role: AssumedRole, name: Callable[[str], str]) -> None:
        self.role = role
        self.name = name
        self.steps: list[tuple[str, bool]] = []

    @abstractmethod
    def open(self) -> Store:
        """The store, its role assumed."""

    @abstractmethod
    def root(self) -> str:
        """The path the assumed role reaches."""

    def remove(self, store: Store, name: str) -> None:
        store.delete(name)

    def run(self) -> BackendCheck:
        value = secrets.token_hex(16)

        try:
            store = self.open_step()
            name = self.name(self.root())
            self._step("write", lambda: store.put(name, value))
            read = self._step("read", lambda: store.get(name))

            if read != value:
                self.steps[-1] = ("read", False)

            self._step("delete", lambda: self.remove(store, name))
        except SecretBackendError as e:
            text = str(e)
            status: CheckStatus = (
                "unauthorized" if any(m in text for m in REFUSED) else "error"
            )

            return self._answer(status, text)

        if read != value:
            return self._answer("error", f"{name} read back a different value")

        return self._answer(
            "connected", f"wrote, read and deleted {name} as {self.role.role}"
        )

    def open_step(self) -> Store:
        try:
            store = self.open()
        except SecretBackendError:
            self.steps.append(("assume role", False))
            raise

        self.steps.append(("assume role", True))

        return store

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
