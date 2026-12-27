"""The role and region a secrets connection names."""

from __future__ import annotations

import re
from collections.abc import Mapping

from action_platform.core.secrets import SecretBackendError

ROLE = re.compile(r"arn:aws[\w-]*:iam::\d{12}:role/[\w+=,.@/-]+")
ACCOUNT = re.compile(r"\d{12}")
REGION = re.compile(r"[a-z]{2}(-[a-z]+)+-\d")
DEFAULT_REGION = "us-east-1"


def role_of(settings: Mapping[str, str], role_path: str) -> str:
    """The role ARN as given, or `role_path` in the account ID given in `role` or `account`."""
    role = (settings.get("role") or "").strip()
    value = role or (settings.get("account") or "").strip()

    if ACCOUNT.fullmatch(value):
        return f"arn:aws:iam::{value}:{role_path}"

    return value


def connection_of(
    settings: Mapping[str, str], slug: str, role_path: str
) -> tuple[str, str]:
    """The role and region of a `slug` connection; `region` defaults to us-east-1."""
    role = role_of(settings, role_path)

    if not ROLE.fullmatch(role):
        name = role_path.rsplit("/", 1)[-1]

        raise SecretBackendError(
            f"the {slug} connection needs the AWS account ID the connect command printed, "
            f"or the ARN of its {name} role (arn:aws:iam::<account>:{role_path})"
        )

    region = (settings.get("region") or "").strip() or DEFAULT_REGION

    if not REGION.fullmatch(region):
        raise SecretBackendError(f"{region!r} is not an AWS region")

    return role, region
