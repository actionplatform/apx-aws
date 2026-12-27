"""What an `aws-ssm` connection names: the account whose connect stack made the role the platform assumes (or the role itself), the region and the parameter tier."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from action_platform.core.secrets import SecretBackendError

from apx_aws.shared.secrets.settings import DEFAULT_REGION, connection_of

ROLE_PATH = "role/action-platform/ActionPlatformSecrets"
TIERS = {"standard": "Standard", "advanced": "Advanced"}
LIMITS = {"Standard": 4096, "Advanced": 8192}


@dataclass(frozen=True)
class SsmSettings:
    role: str
    region: str = DEFAULT_REGION
    tier: str = "Standard"

    @property
    def limit(self) -> int:
        """The largest value, in bytes, a parameter of the tier holds."""
        return LIMITS[self.tier]

    @classmethod
    def parse(cls, settings: Mapping[str, str]) -> SsmSettings:
        """`role` is the connect stack's role ARN, else `account` its account ID; `region` defaults to us-east-1; `tier` is standard or advanced."""
        role, region = connection_of(settings, "aws-ssm", ROLE_PATH)

        tier = (settings.get("tier") or "standard").strip().lower()

        if tier not in TIERS:
            raise SecretBackendError(
                f"tier {tier!r} is not one of: {', '.join(sorted(TIERS))}"
            )

        return cls(role, region, TIERS[tier])
