"""AWS SSM Parameter Store as a secret backend, built in: `SecureString` parameters under `/action-platform/`, written with the role of the organization's own secrets connection."""

from pathlib import Path

from action_platform.providers.secrets.aws_ssm.backend import SsmBackend

CONNECT_TEMPLATE = Path(__file__).with_name("connect.yaml")

__all__ = ["CONNECT_TEMPLATE", "SsmBackend"]
