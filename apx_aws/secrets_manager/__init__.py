"""AWS Secrets Manager as a secret backend: secrets under `action-platform-<key>/`, written with the role of the organization's own secrets connection."""

from apx_aws.secrets_manager.backend import SecretsManagerBackend

CONNECT_TEMPLATE = SecretsManagerBackend.connect_template

__all__ = ["CONNECT_TEMPLATE", "SecretsManagerBackend"]
