"""What an `aws-ssm` connection names: the role the platform assumes, the region and the parameter tier."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from action_platform.core.secrets import SecretBackendError

ROLE = re.compile(r"arn:aws[\w-]*:iam::\d{12}:role/[\w+=,.@/-]+")
REGION = re.compile(r"[a-z]{2}(-[a-z]+)+-\d")
DEFAULT_REGION = "us-east-1"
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
        """`role` is the connect stack's role ARN; `region` defaults to us-east-1; `tier` is standard or advanced."""
        role = (settings.get("role") or "").strip()

        if not ROLE.fullmatch(role):
            raise SecretBackendError(
                "the aws-ssm connection needs the ARN of the ActionPlatformSecrets role "
                "(arn:aws:iam::<account>:role/action-platform/ActionPlatformSecrets)"
            )

        region = (settings.get("region") or "").strip() or DEFAULT_REGION

        if not REGION.fullmatch(region):
            raise SecretBackendError(f"{region!r} is not an AWS region")

        tier = (settings.get("tier") or "standard").strip().lower()

        if tier not in TIERS:
            raise SecretBackendError(
                f"tier {tier!r} is not one of: {', '.join(sorted(TIERS))}"
            )

        return cls(role, region, TIERS[tier])
