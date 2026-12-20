"""Checking, reading and removing an `aws/lambda` stack."""

from __future__ import annotations

from typing import TYPE_CHECKING

from action_platform.abc import ObserveDriver
from action_platform.core.context import Context, Diagnosis
from action_platform.core.exception import DeployError

from apx_aws.lambda_.checks.template import excluded
from apx_aws.lambda_.checks.tooling import DockerCheck
from apx_aws.lambda_.deploy.parts import Parts
from apx_aws.lambda_.deploy.sam import HINT
from apx_aws.lambda_.deploy.spec import Spec
from apx_aws.lambda_.deploy.stack import outputs_of, url_of
from apx_aws.lambda_.observe.observe import CloudWatchObserver
from apx_aws.shared.runtime import shell

if TYPE_CHECKING:
    from apx_aws.lambda_.deploy.target import LambdaTarget


class Maintenance:
    def __init__(self, target: LambdaTarget) -> None:
        self.target = target

    def preflight(self, ctx: Context) -> None:
        shell.require("sam", HINT)
        shell.require("aws", "https://aws.amazon.com/cli/")
        spec = self.target.spec(ctx)
        spec.deployable()
        self._ready(spec)
        spec.stack
        docker = DockerCheck().run(spec)

        if docker is not None and not docker.ok:
            raise DeployError(f"{docker.detail}. To fix: {docker.fix}")

        parts = self._parts(ctx, spec)
        shell.aws(
            "sts", "get-caller-identity", region=spec.region, env=parts.access.env
        )
        parts.sam.validate()

    def diagnose(self, ctx: Context) -> Diagnosis:
        spec = self.target.spec(ctx)
        stack = spec.stack
        parts = self._parts(ctx, spec)
        row = parts.stack.describe()

        if row is None:
            return Diagnosis(
                ok=False,
                target=self.target.name,
                status="missing",
                details={"stack": stack},
            )

        return self._diagnosis(stack, row, parts)

    def observer(self, ctx: Context) -> ObserveDriver | None:
        """The scope's stack read with the identity its deploy acts as; None when there is none here."""
        try:
            spec = self.target.spec(ctx)
            access = self.target.credentials(ctx, spec).access(spec)
            spec.stack
        except DeployError:
            return None

        return CloudWatchObserver(spec, access)

    def delete(self, ctx: Context) -> None:
        """The stage's stack goes, and with it the execution role SAM created."""
        spec = self.target.spec(ctx)
        spec.deployable()
        parts = self._parts(ctx, spec)

        if parts.stack.describe() is None:
            return

        parts.sam.delete()

    def _parts(self, ctx: Context, spec: Spec) -> Parts:
        return self.target.parts(spec, self.target.credentials(ctx, spec).access(spec))

    def _ready(self, spec: Spec) -> None:
        reason = excluded(spec)

        if reason is not None:
            raise DeployError(reason)

        if not spec.template.exists:
            raise DeployError(
                "template.yaml not found: apply the aws/lambda overlay first"
            )

    def _diagnosis(self, stack: str, row: dict, parts: Parts) -> Diagnosis:
        status = row.get("StackStatus", "")
        outputs = outputs_of(row)

        return Diagnosis(
            ok=status.endswith("_COMPLETE") and not status.startswith("ROLLBACK"),
            target=self.target.name,
            status=status,
            url=url_of(outputs),
            details={
                "stack": stack,
                **{k: str(v) for k, v in outputs.items()},
                "domains": ",".join(parts.stack.domains()),
                "resources": ",".join(parts.stack.resource_types()),
            },
        )
