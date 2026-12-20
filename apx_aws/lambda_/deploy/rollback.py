"""Rolling an `aws/lambda` stack back: CloudFormation for a failed update, else the `live` alias."""

from __future__ import annotations

from typing import TYPE_CHECKING

from action_platform.core.context import Context
from action_platform.core.exception import DeployError

from apx_aws.lambda_.abc import Alias
from apx_aws.lambda_.checks.template import ALIAS_FIX, NO_ALIAS
from apx_aws.lambda_.deploy.spec import Spec
from apx_aws.lambda_.deploy.stack import FAILED_CREATION, FAILED_OPERATION

if TYPE_CHECKING:
    from apx_aws.lambda_.deploy.target import LambdaTarget


class Rollback:
    def __init__(self, target: LambdaTarget) -> None:
        self.target = target

    def run(self, ctx: Context, to_version: str | None = None) -> None:
        """A stack whose update failed goes back to its previous state through CloudFormation; a healthy one points `live` back at the previous version, or at `to_version`, a published Lambda version."""
        spec = self.target.spec(ctx)
        spec.deployable()
        access = self.target.credentials(ctx, spec).access(spec)
        parts = self.target.parts(spec, access)
        status = parts.stack.status()

        if status in FAILED_OPERATION:
            self._refuse_version(spec, status, to_version)
            parts.stack.rollback()

            return

        self._guard(spec, status)
        parts.alias.point(self._earlier(spec, parts.alias, to_version))

    def _refuse_version(
        self, spec: Spec, status: str | None, to_version: str | None
    ) -> None:
        if to_version:
            raise DeployError(
                f"{spec.stack} is {status}: CloudFormation rolls it back to its previous state only, not to version {to_version}"
            )

    def _guard(self, spec: Spec, status: str | None) -> None:
        if (
            status is None
            or status in FAILED_CREATION
            or not status.endswith("_COMPLETE")
            or status == "DELETE_COMPLETE"
        ):
            raise DeployError(
                f"{spec.stack} is {status or 'missing'}: neither CloudFormation nor the live alias can roll it back"
            )

        if not spec.template.takes_alias:
            raise DeployError(
                f"{spec.stack} is {status}, which CloudFormation does not roll back, and {NO_ALIAS}. To fix: {ALIAS_FIX}"
            )

    def _earlier(self, spec: Spec, alias: Alias, to_version: str | None) -> str:
        published = alias.versions()

        if to_version:
            if to_version not in published:
                raise DeployError(
                    f"{to_version} is not a published version of {spec.function}: "
                    f"to_version takes a Lambda version number ({', '.join(published) or 'none yet'})"
                )

            return to_version

        live = alias.read()["version"]
        earlier = [v for v in published if int(v) < int(live)]

        if not earlier:
            raise DeployError(f"{spec.function} has no version before {live}")

        return earlier[-1]
