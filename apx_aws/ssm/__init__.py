"""AWS SSM Parameter Store as a secret backend: `SecureString` parameters under `/action-platform-<key>/` (`/action-platform/` for a role made before), written with the role of the organization's own secrets connection."""

from apx_aws.ssm.backend import SsmBackend

CONNECT_TEMPLATE = SsmBackend.connect_template

__all__ = ["CONNECT_TEMPLATE", "SsmBackend"]
