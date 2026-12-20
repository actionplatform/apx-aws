"""What a `LambdaTarget` resolves from its options: the spec of a stage, the identity it acts as, the parts wired to it."""

from __future__ import annotations

from pathlib import Path

from action_platform.core.context import Context
from action_platform.core.exception import DeployError
from action_platform.core.language_runtime import RuntimeVersion

from apx_aws.lambda_.deploy.alias import LambdaAlias
from apx_aws.lambda_.deploy.parts import Parts
from apx_aws.lambda_.deploy.runtimes import pin, runtimes_of
from apx_aws.lambda_.deploy.sam import SamCli
from apx_aws.lambda_.deploy.spec import Options, Spec
from apx_aws.lambda_.deploy.stack import CloudFormationStack
from apx_aws.lambda_.observe.labelling import StackLabelling
from apx_aws.shared.abc import Access, Credentials
from apx_aws.shared.account.credentials import credentials_for


class Resolution:
    options: Options

    @classmethod
    def runtimes(cls, language: str) -> list[RuntimeVersion]:
        return runtimes_of(language)

    @classmethod
    def pin_runtime(cls, root: Path, runtime: str) -> list[str]:
        return pin(root, runtime)

    def spec(self, ctx: Context) -> Spec:
        return Spec.of(ctx, self.options)

    def lock_key(self, ctx: Context) -> str | None:
        """The stack name of `ctx.stage`, read from the release the deploy ships; None when it cannot be resolved."""
        try:
            return self.spec(ctx).stack
        except (DeployError, ValueError, OSError):
            return None

    def covers(self, ctx: Context) -> list[str]:
        return self.spec(ctx).covers

    def credentials(self, ctx: Context, spec: Spec) -> Credentials:
        return credentials_for(ctx, spec)

    def parts(self, spec: Spec, access: Access) -> Parts:
        """The implementation of every responsibility for one identity; override to swap one."""
        return Parts(
            access=access,
            stack=CloudFormationStack(spec, access),
            sam=SamCli(spec, access),
            alias=LambdaAlias(spec, access),
            labelling=StackLabelling(spec, access),
        )

    def env(self, ctx: Context) -> dict[str, str] | None:
        """The environment `aws` and `sam` run with: temporary credentials from `role_arn` or the connected account's deploy role, else the caller's own."""
        spec = self.spec(ctx)

        return self.credentials(ctx, spec).access(spec).env
