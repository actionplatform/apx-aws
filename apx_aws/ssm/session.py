"""The role an `aws-ssm` connection assumes."""

from apx_aws.shared.secrets.session import (
    AssumedRole,
    AwsUnavailable,
    MakeClient,
    RoleRefused,
    boto3_client,
)

__all__ = [
    "AssumedRole",
    "AwsUnavailable",
    "MakeClient",
    "RoleRefused",
    "boto3_client",
]
