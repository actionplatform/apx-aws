"""What an `aws-secrets-manager` connection names: the account whose connect stack made the role the platform assumes (or the role itself) and the region."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from apx_aws.shared.secrets.settings import DEFAULT_REGION, connection_of

ROLE_PATH = "role/action-platform/ActionPlatformSecretsManager"
LIMIT = 65536


@dataclass(frozen=True)
class SecretsManagerSettings:
    role: str
    region: str = DEFAULT_REGION

    @classmethod
    def parse(cls, settings: Mapping[str, str]) -> SecretsManagerSettings:
        return cls(*connection_of(settings, "aws-secrets-manager", ROLE_PATH))
