"""The plugin: the aws/lambda overlay, `action-platform aws-lambda` commands, `aws_lambda_*` tools."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from action_platform.abc import ConnectionCheck, Option, Options, Plugin, Surface

from apx_aws.lambda_.tools import cli
from apx_aws.lambda_.tools.tools import register_tools
from apx_aws.shared.account import connection
from apx_aws.shared.account.connect import CLOUDSHELL, connect_command
from apx_aws.shared.naming.grants import LAMBDA


class AwsLambdaPlugin(Plugin):
    slug = "aws-lambda"
    name = "AWS Lambda"
    description = (
        "Deploy to AWS Lambda with SAM; read CloudFormation stacks and functions"
    )
    min_core = "0.88.0"
    needs = [
        "tool: aws, sam (bundled as Python packages when not on PATH)",
        "env: AWS_REGION; credentials from role_arn (the connected account's deploy role, OIDC, no keys) or the AWS CLI chain (SSO, profile, instance role)",
        "net: *.amazonaws.com",
    ]
    options = [
        Option(
            "role_arn",
            "AWS account ID",
            "text",
            help="Paste the account ID the command prints.",
            required=True,
            action_label="Connect AWS",
            action_url=CLOUDSHELL,
            action_copy=connect_command(LAMBDA),
        ),
        Option(
            "region",
            "Default AWS region",
            "text",
            help="Region of every app's stacks unless its [deploy] or samconfig.toml names one, e.g. us-east-1.",
        ),
    ]

    @property
    def overlays(self) -> Path:
        return Path(__file__).parent / "overlays"

    def register(self, surface: Surface) -> None:
        if surface.mcp is not None:
            register_tools(surface.mcp)

        if surface.cli is not None:
            surface.cli.add_typer(cli.app, name="aws-lambda")

    def check_connection(
        self, options: Options, identity: Callable[[str], str] | None = None
    ) -> ConnectionCheck:
        return connection.check(options, identity)
