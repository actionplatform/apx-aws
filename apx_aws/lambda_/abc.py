"""The responsibilities an aws/lambda deploy is made of, one contract each; `LambdaTarget` composes an implementation of every one."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from action_platform.core.context import Check

    from apx_aws.lambda_.deploy.spec import Spec


class Stack(ABC):
    """The scope's CloudFormation stack."""

    @abstractmethod
    def status(self) -> str | None:
        """Its status, or None when there is no stack."""

    @abstractmethod
    def describe(self) -> dict | None:
        """The stack as CloudFormation describes it (status, outputs), or None."""

    @abstractmethod
    def clear_failed_creation(self) -> None:
        """Delete a stack left by a first creation that failed, so the deploy can create it again."""

    @abstractmethod
    def held_boundaries(self) -> list[str]:
        """The execution roles, by logical id, whose older boundary a rollback was refused to put back; empty for any other stuck rollback."""

    @abstractmethod
    def finish_rollback(self) -> None:
        """Complete a rollback stopped by `held_boundaries`, those roles left with the boundary they have, so the deploy can update the stack."""

    @abstractmethod
    def rollback(self) -> None: ...

    @abstractmethod
    def failure(self) -> str | None:
        """Why the latest operation failed: each FAILED resource and its reason."""

    @abstractmethod
    def functions(self) -> list[str]:
        """The names of the stack's Lambda functions."""

    @abstractmethod
    def domains(self) -> list[str]:
        """The custom domain names the stack's resources own."""

    @abstractmethod
    def resource_types(self) -> list[str]:
        """The CloudFormation types of the stack's resources, each once, sorted: what deleting the stack removes."""


class Alias(ABC):
    """The function's `live` alias, the one the HTTP API invokes: which version it serves and how traffic splits between two."""

    @abstractmethod
    def read(self) -> dict:
        """`{"version": primary, "weights": {version: share}}`; raises DeployError when the alias does not exist."""

    @abstractmethod
    def point(self, version: str, weights: dict[str, float] | None = None) -> None:
        """Serve `version`, sending each `weights` version its share (0 to 1) of the invocations."""

    @abstractmethod
    def versions(self) -> list[str]:
        """Published versions, oldest first."""

    @abstractmethod
    def delete_version(self, version: str) -> None: ...

    @abstractmethod
    def aliases(self) -> list[dict]:
        """Every alias of the function as `{"version": primary, "weights": {version: share}}`."""

    @abstractmethod
    def of(self, function: str) -> Alias:
        """The same, for another function of the stack."""

    @abstractmethod
    def errors(self, version: str, window: int) -> dict[str, float]:
        """Errors, Throttles and Invocations of `version` over the last `window` seconds."""


class Sam(ABC):
    """The SAM CLI on the repository."""

    @abstractmethod
    def build(self) -> None: ...

    @abstractmethod
    def deploy(self, parameters: dict[str, str] | None = None) -> None: ...

    @abstractmethod
    def delete(self) -> None: ...

    @abstractmethod
    def validate(self) -> None: ...


class Labelling(ABC):
    """The tags and the description a deploy leaves on what stack tags do not reach."""

    @abstractmethod
    def apply(self) -> None: ...


class Readiness(ABC):
    """One check a deploy needs to pass, run without building or changing anything."""

    id: str

    @abstractmethod
    def run(self, spec: Spec) -> Check: ...
