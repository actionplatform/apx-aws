"""The responsibilities an aws/amplify deploy is made of, one contract each; `AmplifyTarget` and `Hosting` compose an implementation of every one."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from action_platform.core.context import Check, Context, DeployResult, Diagnosis

    from apx_aws.amplify.deploy.hosting import Hosting
    from apx_aws.amplify.deploy.models import App, Branch
    from apx_aws.amplify.deploy.spec import Spec


class Readiness(ABC):
    """One check a deploy needs to pass, run without building or changing anything."""

    id: str

    @abstractmethod
    def run(self, spec: Spec) -> Check: ...


class Apps(ABC):
    """The Amplify apps of the account."""

    @abstractmethod
    def find(self, name: str) -> App | None: ...

    @abstractmethod
    def create(self, name: str, tags: dict[str, str], description: str) -> App: ...

    @abstractmethod
    def label(self, arn: str, tags: dict[str, str]) -> None:
        """`tags` set on the app or branch at `arn`."""

    @abstractmethod
    def describe(self, app: App, description: str) -> None: ...

    @abstractmethod
    def domains(self, app: App) -> list[dict]:
        """The custom domain associations of the app."""

    @abstractmethod
    def associate(self, app: App, domain: str, prefix: str, branch: str) -> dict:
        """The association of `domain`, its `prefix` routed to `branch`."""

    @abstractmethod
    def reassociate(self, app: App, association: dict, sub: dict, branch: str) -> dict:
        """`association` with the subdomain `sub` routed to `branch` and the others as they were."""

    @abstractmethod
    def delete(self, app: App) -> None: ...


class Branches(ABC):
    """The branches of an app, one per scope."""

    @abstractmethod
    def find(self, app: App, name: str) -> Branch | None: ...

    @abstractmethod
    def create(
        self, app: App, name: str, stage: str, tags: dict[str, str]
    ) -> Branch: ...

    @abstractmethod
    def record(self, app: App, branch: Branch, version: str, line: str) -> None:
        """The branch's description: its own `line`, then the versions deployed here, newest first."""

    @abstractmethod
    def set_environment(self, app: App, branch: str, variables: dict[str, str]) -> None:
        """The branch's environment variables merged with `variables`."""

    @abstractmethod
    def names(self, app: App) -> list[str]:
        """The names of the app's branches."""

    @abstractmethod
    def delete(self, app: App, branch: str) -> None: ...


class Jobs(ABC):
    """The manual deployments of a branch and the jobs that run them."""

    @abstractmethod
    def recent(self, app: App, branch: str) -> list[dict]:
        """The latest jobs of the branch, newest first."""

    @abstractmethod
    def running(self, app: App, branch: str) -> dict | None:
        """The job still in flight on the branch, or None."""

    @abstractmethod
    def publish(self, app: App, branch: str, archive: bytes) -> str:
        """A manual deployment of `archive` on `branch`; the job id."""

    @abstractmethod
    def wait(self, app: App, branch: str, job: str, timeout: int = ...) -> dict:
        """The job once it is done; raises DeployError when it outlasts `timeout`."""


class Publisher(ABC):
    """Builds the artifacts and publishes them to the scope's branch."""

    @abstractmethod
    def publish(
        self,
        spec: Spec,
        hosting: Hosting,
        root: Path,
        version: str,
        variables: dict[str, str] | None = None,
    ) -> DeployResult: ...


class Rollback(ABC):
    """Builds an earlier version again from its tag and publishes it."""

    @abstractmethod
    def run(
        self, ctx: Context, spec: Spec, hosting: Hosting, to_version: str | None
    ) -> None: ...


class Diagnose(ABC):
    """What is deployed on the scope's branch."""

    @abstractmethod
    def run(self, spec: Spec, hosting: Hosting) -> Diagnosis: ...
