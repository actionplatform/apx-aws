"""The check that the AWS credentials work."""

from __future__ import annotations

from action_platform.core.context import Check
from action_platform.core.exception import DeployError

from apx_aws.amplify.abc import Readiness
from apx_aws.amplify.deploy.spec import Spec
from apx_aws.shared.abc import Access
from apx_aws.shared.runtime import shell


class CredentialsCheck(Readiness):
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
                fix="connect the AWS account under Settings › Plugins (AWS Amplify or AWS Lambda)",
            )

        return Check(self.id, True, self.identity.get("Arn", "credentials work"))
