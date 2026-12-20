"""The steps a deployment strategy asks of `aws/lambda`, over Lambda versions and the weighted `live` alias the HTTP API invokes. Shadow needs `mirror`, which Lambda cannot do: an alias splits invocations between versions but cannot copy them."""

from __future__ import annotations

from typing import TYPE_CHECKING

from action_platform.abc import TargetOperations
from action_platform.core.exception import DeployError
from action_platform.core.rollout.operations import OperationContext, OperationResult
from action_platform.runtime.logging import emit

from apx_aws.lambda_.deploy.probe import Probe
from apx_aws.lambda_.deploy.retirement import Retirement
from apx_aws.lambda_.deploy.rollout import Rollout
from apx_aws.lambda_.deploy.traffic import observe, split

if TYPE_CHECKING:
    from apx_aws.lambda_.deploy.target import LambdaTarget

__all__ = ["LambdaOperations", "split"]

WRITES = ("deploy_new", "shift", "replace", "retire_old", "rollback")
MOVES = (*WRITES, "status")


class LambdaOperations(TargetOperations):
    name = "aws/lambda"

    def __init__(self, target: LambdaTarget) -> None:
        self.target = target
        self.rollout = Rollout(target)
        self.retirement = Retirement(target)
        self.probe = Probe(target)

    def supports(self) -> set[str]:
        return {
            "deploy_new",
            "shift",
            "replace",
            "retire_old",
            "rollback",
            "health",
            "status",
        }

    def mirror(self, ctx: OperationContext) -> OperationResult:
        return OperationResult(
            False,
            "aws/lambda cannot mirror: a Lambda alias splits invocations between versions but cannot copy them, so shadow is unsupported",
        )

    def deploy_new(self, ctx: OperationContext) -> OperationResult:
        return self._run(ctx, self.rollout.deploy_new)

    def shift(self, ctx: OperationContext) -> OperationResult:
        return self._run(ctx, self.rollout.shift)

    def replace(self, ctx: OperationContext) -> OperationResult:
        return self._run(ctx, self.rollout.replace)

    def retire_old(self, ctx: OperationContext) -> OperationResult:
        return self._run(ctx, self.retirement.retire_old)

    def rollback(self, ctx: OperationContext) -> OperationResult:
        return self._run(ctx, self.retirement.rollback)

    def health(self, ctx: OperationContext) -> OperationResult:
        return self._run(ctx, self.probe.health)

    def status(self, ctx: OperationContext) -> OperationResult:
        return self._run(ctx, self.probe.status)

    def _run(self, ctx: OperationContext, step) -> OperationResult:
        emit(f"aws/lambda {ctx.operation or step.__name__} {ctx.params or ''}")

        try:
            spec = self.target.spec(ctx.deploy)

            if step.__name__ in WRITES:
                spec.deployable()

            access = self.target.credentials(ctx.deploy, spec).access(spec)
            emit(f"function {spec.function} in {spec.region or 'the default region'}")
            parts = self.target.parts(spec, access)
            result = step(ctx, spec, parts)

            if result.ok and step.__name__ in MOVES and spec.template.takes_alias:
                observe(ctx, parts, result)
        except DeployError as e:
            result = OperationResult(False, str(e)[-500:])

        emit(("ok: " if result.ok else "failed: ") + result.detail)

        return result
