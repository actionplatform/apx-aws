"""What an `aws-ssm` connection names: the account whose connect stack made the role the platform assumes (or the role itself), the region and the parameter tier."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from action_platform.core.secrets import SecretBackendError

ROLE = re.compile(r"arn:aws[\w-]*:iam::\d{12}:role/[\w+=,.@/-]+")
ACCOUNT = re.compile(r"\d{12}")
ROLE_PATH = "role/action-platform/ActionPlatformSecrets"
REGION = re.compile(r"[a-z]{2}(-[a-z]+)+-\d")
DEFAULT_REGION = "us-east-1"
TIERS = {"standard": "Standard", "advanced": "Advanced"}
LIMITS = {"Standard": 4096, "Advanced": 8192}


def role_of(settings: Mapping[str, str]) -> str:
    """The role ARN as given, or the connect stack's role in the account ID given in `role` or `account`."""
    role = (settings.get("role") or "").strip()
    value = role or (settings.get("account") or "").strip()

    if ACCOUNT.fullmatch(value):
        return f"arn:aws:iam::{value}:{ROLE_PATH}"

    return value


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
        role = role_of(settings)

        if not ROLE.fullmatch(role):
            raise SecretBackendError(
                "the aws-ssm connection needs the AWS account ID the connect command printed, "
                "or the ARN of its ActionPlatformSecrets role "
                f"(arn:aws:iam::<account>:{ROLE_PATH})"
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
