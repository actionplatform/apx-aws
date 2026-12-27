"""The plugin: the aws/amplify deploy target, on the AWS account the connect stack connects."""

from __future__ import annotations

from collections.abc import Callable

from action_platform.abc import ConnectionCheck, Option, Options, Plugin

from apx_aws.shared.account import connection
from apx_aws.shared.account.connect import CLOUDSHELL, connect_command
from apx_aws.shared.naming.grants import AMPLIFY


class AwsAmplifyPlugin(Plugin):
    slug = "aws-amplify"
    name = "AWS Amplify"
    description = "Deploy a static build to AWS Amplify Hosting, one branch per scope"
    min_core = "0.88.0"
    needs = [
        "tool: aws (bundled as a Python package when not on PATH), and what amplify.yml's commands run (node, npm)",
        "env: AWS_REGION; credentials from role_arn (the connected account's deploy role, OIDC, no keys) or the AWS CLI chain",
        "net: *.amazonaws.com, *.amplifyapp.com",
    ]
    options = [
        Option(
            "role_arn",
            "AWS account ID",
            "text",
            help="The same account ID as AWS Lambda's when it is one account. Amplify has its own role: run this command, then paste the ID it prints.",
            required=True,
            action_label="Connect AWS",
            action_url=CLOUDSHELL,
            action_copy=connect_command(AMPLIFY),
        ),
    ]

    def check_connection(
        self, options: Options, identity: Callable[[str], str] | None = None
    ) -> ConnectionCheck:
        return connection.check(options, identity, AMPLIFY)
