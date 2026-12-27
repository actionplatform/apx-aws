"""`aws/lambda`: a SAM stack per stage. Deploy = `sam build` + `sam deploy --config-env <stage>`; rollback = CloudFormation rollback of a failed update, else the `live` alias back to the previous version; diagnose = stack status and the HTTP API url.

Credentials, in order: `role_arn` under `[deploy]` — the target assumes that role with a platform token (`sts assume-role-with-web-identity`); the organization's connected account (`AP_AWS_LAMBDA_ROLE_ARN` with `AP_APP`) — the deploy role the connect stack made, scoped to the app by the token's session tag; neither — the AWS CLI's own chain (profile, SSO, instance role). No access key anywhere."""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any

from action_platform.abc import DeployTarget, ObserveDriver, TargetOperations
from action_platform.abc.network import Origin
from action_platform.core.context import Check, Context, DeployResult, Diagnosis
from action_platform.plugins import machine_env

from apx_aws.lambda_.deploy.deployment import Deployment
from apx_aws.lambda_.deploy.handover import Handover
from apx_aws.lambda_.deploy.maintenance import Maintenance
from apx_aws.lambda_.deploy.network import KIND
from apx_aws.lambda_.deploy.operations import LambdaOperations
from apx_aws.lambda_.deploy.parts import Parts
from apx_aws.lambda_.deploy.pruner import VersionPruner
from apx_aws.lambda_.deploy.readiness import ReadinessGates
from apx_aws.lambda_.deploy.resolution import Resolution
from apx_aws.lambda_.deploy.rollback import Rollback
from apx_aws.lambda_.deploy.spec import Options, Spec
from apx_aws.shared.abc import Health
from apx_aws.shared.runtime.health import HttpHealth

__all__ = ["LambdaTarget", "Parts"]


class LambdaTarget(Resolution, DeployTarget):
    name = "aws/lambda"
    health: Health = HttpHealth()

    def __init__(
        self,
        region: str | None = None,
        config: str = "samconfig.toml",
        role_arn: str | None = None,
        session_name: str = "action-platform",
        app: str | None = None,
        health: str = "/health",
        retain_versions: int | None = None,
        function: str | None = None,
        prune_versions: bool = False,
        max_errors: int = 0,
        max_throttles: int = 0,
        health_window: int = 300,
        scopes: dict[str, dict[str, str]] | None = None,
        main_scope: str | None = None,
        shared_scopes: list[str] | tuple[str, ...] = (),
        **_: object,
    ) -> None:
        self.options = Options(
            region=region
            or os.environ.get("AWS_REGION")
            or os.environ.get("AWS_DEFAULT_REGION"),
            config=config,
            role_arn=role_arn or machine_env().get("AWS_ROLE_ARN"),
            session_name=session_name,
            app=app,
            health=health,
            retain_versions=retain_versions,
            function=function,
            prune_versions=prune_versions,
            max_errors=max_errors,
            max_throttles=max_throttles,
            health_window=health_window,
            scopes=dict(scopes or {}),
            main_scope=main_scope,
            shared_scopes=tuple(shared_scopes),
        )
        self._workload: dict[str, str] = {}

    @classmethod
    def origin(cls, options: Mapping[str, Any], env: Mapping[str, str]) -> Origin:
        """No fixed address; a deploy that carries a VPC puts the functions in it."""
        return Origin(target=cls.name, joins=KIND)

    def environment(self, ctx: Context, variables: dict[str, str]) -> None:
        """What the platform hands the function on the next deploy only (`AP_RUNTIME_TOKEN`, `AP_API_URL`, `DATABASE_URL`); kept in memory, never logged."""
        self._workload = dict(variables)

    def apply_environment(self, ctx: Context, variables: dict[str, str]) -> None:
        """Write `variables` to the scope's stack now, for a target a CI job deploys: the job's `sam deploy` keeps them."""
        if not variables:
            return

        spec = self.spec(ctx)
        spec.deployable()
        access = self.credentials(ctx, spec).access(spec)
        described = self.parts(spec, access).stack.describe()

        Handover(spec, access).run(variables, described)

    def operations(self) -> TargetOperations:
        return LambdaOperations(self)

    def preflight(self, ctx: Context) -> None:
        Maintenance(self).preflight(ctx)

    def readiness(self, ctx: Context) -> list[Check]:
        return ReadinessGates(self).run(ctx)

    def deploy(self, ctx: Context, prune: bool = True) -> DeployResult:
        variables, self._workload = self._workload, {}

        return Deployment(self).run(ctx, variables, prune)

    def prune(self, spec: Spec, parts: Parts) -> None:
        """With `prune_versions`, the stale versions of every function of the stack that has an alias; best effort, a failure never fails the deploy."""
        VersionPruner().run(spec, parts)

    def rollback(self, ctx: Context, to_version: str | None = None) -> None:
        """A stack whose update failed goes back to its previous state through CloudFormation; a healthy one points `live` back at the previous version, or at `to_version`, a published Lambda version."""
        Rollback(self).run(ctx, to_version)

    def diagnose(self, ctx: Context) -> Diagnosis:
        return Maintenance(self).diagnose(ctx)

    def observer(self, ctx: Context) -> ObserveDriver | None:
        """The scope's stack read with the identity its deploy acts as; None when there is none here."""
        return Maintenance(self).observer(ctx)

    def delete(self, ctx: Context) -> None:
        """The stage's stack goes, and with it the execution role SAM created."""
        Maintenance(self).delete(ctx)
