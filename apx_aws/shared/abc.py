"""The contracts every AWS deploy target shares."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from apx_aws.shared.account.account import Connected


class AccountOptions(Protocol):
    @property
    def role_arn(self) -> str | None: ...

    @property
    def session_name(self) -> str: ...

    @property
    def region(self) -> str | None: ...


class AccountSpec(Protocol):
    """What a target's spec says about the AWS identity a deploy acts as."""

    @property
    def options(self) -> AccountOptions: ...

    @property
    def connected(self) -> Connected | None: ...

    @property
    def region(self) -> str | None: ...


@dataclass(frozen=True)
class Access:
    """How `aws` and `sam` run: `env` holds temporary credentials (None: the caller's own), `deploy_role` the role they act as when it is known up front."""

    env: dict[str, str] | None
    deploy_role: str | None = None


class Credentials(ABC):
    """Which AWS identity the deploy acts as."""

    @abstractmethod
    def access(self, spec: AccountSpec) -> Access: ...


class Health(ABC):
    """Whether the deployed application answers."""

    @abstractmethod
    def answers(self, url: str) -> str | None:
        """None when `url` answers 2xx in time; otherwise what it did instead."""
