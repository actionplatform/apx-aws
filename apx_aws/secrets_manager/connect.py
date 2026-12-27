"""The one-click connect: a CloudShell command that deploys the Secrets Manager connect stack, served by the platform, and prints the account ID the connection's only field takes."""

from __future__ import annotations

from action_platform.abc.plugin import Option

from apx_aws.shared.account.connect import CLOUDSHELL, stack_command
from apx_aws.shared.naming.grants import SECRETS_MANAGER

TEMPLATE = "{issuer}/api/v1/services/secrets/backends/aws-secrets-manager/connect.yaml"


OPTIONS = (
    Option(
        "account",
        "AWS account ID",
        "text",
        help="Paste the account ID the command prints.",
        required=True,
        action_label="Connect AWS",
        action_url=CLOUDSHELL,
        action_copy=stack_command(TEMPLATE, "ap-secrets-manager.yaml", SECRETS_MANAGER),
    ),
)
