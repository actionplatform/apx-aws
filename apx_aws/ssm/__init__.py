"""AWS SSM Parameter Store as a secret backend: `SecureString` parameters under `/action-platform/`, written with the role of the organization's own secrets connection."""

from apx_aws.ssm.backend import SsmBackend

CONNECT_TEMPLATE = SsmBackend.connect_template

__all__ = ["CONNECT_TEMPLATE", "SsmBackend"]
