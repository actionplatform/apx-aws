"""Readiness for the AWS account: the region, the capabilities and the credentials."""

from __future__ import annotations

from action_platform.core.context import Check
from action_platform.core.exception import DeployError

from apx_aws.lambda_.abc import Readiness
from apx_aws.lambda_.deploy.spec import Spec
from apx_aws.shared.abc import Access
from apx_aws.shared.runtime import shell


class RegionCheck(Readiness):
    """Whether a region resolves: `sam deploy` has none to fall back on."""

    id = "aws.region"

    def run(self, spec: Spec) -> Check:
        region = spec.region

        if region:
            return Check(self.id, True, region)

        return Check(
            self.id,
            False,
            "no AWS region: none under [deploy], none in samconfig.toml and no default region on the AWS Lambda connection",
            fix='set `region = "<aws-region>"` under [deploy] in the configuration of the app, or the default region in the AWS Lambda plugin',
        )


class CapabilitiesCheck(Readiness):
    """The capabilities the deploy runs with: samconfig.toml's own, plus whatever the template needs that it does not set."""

    id = "aws.capabilities"

    def run(self, spec: Spec) -> Check:
        declared = spec.config.declared_capabilities
        missing = spec.args.missing_capabilities
        running = list(dict.fromkeys([*declared, *missing]))

        if not running:
            return Check(self.id, True, "none needed")

        if missing and declared:
            return Check(
                self.id,
                True,
                f"{' '.join(running)} (samconfig.toml sets {' '.join(declared)}, the deploy adds {' '.join(missing)})",
            )

        return Check(self.id, True, " ".join(running))


class CredentialsCheck(Readiness):
    """Who the deploy acts as; `identity` keeps the answer for the permissions check."""

    id = "aws.credentials"

    def __init__(self, access: Access) -> None:
        self.access = access
        self.identity: dict = {}

    def run(self, spec: Spec) -> Check:
        try:
            self.identity = shell.aws(
                "sts", "get-caller-identity", region=spec.region, env=self.access.env
            )
        except DeployError as e:
            return Check(
                self.id,
                False,
                str(e),
                fix="connect the AWS account in the AWS Lambda plugin",
            )

        return Check(self.id, True, self.identity.get("Arn", "credentials work"))
