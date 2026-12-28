"""The readiness gates of an `aws/lambda` deploy, in the order they stop it."""

from __future__ import annotations

from typing import TYPE_CHECKING

from action_platform.core.context import Check, Context
from action_platform.core.exception import DeployError

from apx_aws.lambda_.checks.credentials import (
    CapabilitiesCheck,
    CredentialsCheck,
    RegionCheck,
)
from apx_aws.lambda_.checks.network import NetworkCheck
from apx_aws.lambda_.checks.permissions import PermissionsCheck
from apx_aws.lambda_.checks.runtime import RuntimeCheck
from apx_aws.lambda_.checks.stack import (
    SharedStackCheck,
    StackNameCheck,
    StackStateCheck,
)
from apx_aws.lambda_.checks.template import (
    AliasCheck,
    ArchitectureCheck,
    BoundaryCheck,
    SupportedCheck,
    TemplateCheck,
    TemplateValidCheck,
)
from apx_aws.lambda_.checks.tooling import DockerCheck, ToolCheck
from apx_aws.lambda_.deploy.sam import HINT
from apx_aws.lambda_.deploy.spec import Spec
from apx_aws.shared.abc import Access
from apx_aws.shared.account.keys import fix_for

if TYPE_CHECKING:
    from apx_aws.lambda_.deploy.target import LambdaTarget


class ReadinessGates:
    def __init__(self, target: LambdaTarget) -> None:
        self.target = target

    def run(self, ctx: Context) -> list[Check]:
        spec = self.target.spec(ctx)
        checks, passed = self._static(spec)

        if not passed:
            return checks

        if ctx.observed:
            return checks + self._observed(ctx, spec)

        return self._live(ctx, spec, checks)

    def _static(self, spec: Spec) -> tuple[list[Check], bool]:
        """The checks that read the repository only; False once one fails."""
        checks = [
            ToolCheck("sam", HINT).run(spec),
            ToolCheck("aws", "https://aws.amazon.com/cli/").run(spec),
        ]

        for gate in (
            SupportedCheck(),
            SharedStackCheck(),
            TemplateCheck(),
            StackNameCheck(),
            RegionCheck(),
            CapabilitiesCheck(),
        ):
            checks.append(gate.run(spec))

            if not checks[-1].ok:
                return checks, False

        checks.append(AliasCheck().run(spec))
        network = NetworkCheck().run(spec)

        if network is not None:
            checks.append(network)

        for optional in (ArchitectureCheck(), RuntimeCheck()):
            found = optional.run(spec)

            if found is None:
                continue

            checks.append(found)

            if not found.ok:
                return checks, False

        return checks, True

    def _live(self, ctx: Context, spec: Spec, checks: list[Check]) -> list[Check]:
        docker = DockerCheck().run(spec)

        if docker is not None:
            checks.append(docker)

            if not docker.ok:
                return checks

        try:
            access = self.target.credentials(ctx, spec).access(spec)
        except DeployError as e:
            checks.append(
                Check(
                    CredentialsCheck.id,
                    False,
                    str(e),
                    fix=fix_for(
                        str(e), "connect the AWS account in the AWS Lambda plugin"
                    ),
                )
            )

            return checks

        credentials = CredentialsCheck(access)
        checks.append(credentials.run(spec))

        if not checks[-1].ok:
            return checks

        return checks + self._deployable(spec, access, credentials)

    def _deployable(
        self, spec: Spec, access: Access, credentials: CredentialsCheck
    ) -> list[Check]:
        parts = self.target.parts(spec, access)
        checks = []

        if spec.connected:
            checks.append(BoundaryCheck().run(spec))

        checks.append(StackStateCheck(parts.stack).run(spec))
        permissions = PermissionsCheck(access, credentials).run(spec)

        if permissions is not None:
            checks.append(permissions)

        checks.append(TemplateValidCheck(parts.sam).run(spec))

        return checks

    def _observed(self, ctx: Context, spec: Spec) -> list[Check]:
        """A stack its own pipeline deploys, with its own identity: the platform's credentials and permissions say nothing about that deploy, so only the stack's state is read, and only when an identity can read it."""
        try:
            access = self.target.credentials(ctx, spec).access(spec)
        except DeployError:
            access = None

        if access is None or not CredentialsCheck(access).run(spec).ok:
            return [
                TemplateValidCheck(self.target.parts(spec, Access(None)).sam).run(spec)
            ]

        parts = self.target.parts(spec, access)

        return [
            StackStateCheck(parts.stack, recovers=False).run(spec),
            TemplateValidCheck(parts.sam).run(spec),
        ]
