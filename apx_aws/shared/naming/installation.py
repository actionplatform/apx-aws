"""Which platform installation a name belongs to: one AWS account may be connected to several, so the connect stacks, their roles and what the roles reach carry a key made from the installation's issuer."""

from __future__ import annotations

import hashlib
import re

LENGTH = 12
CONNECT_ROLE = re.compile(r":role/action-platform/ActionPlatform(?:Deploy|Secrets)$")
OWN_ROLE = re.compile(
    rf":role/action-platform/ActionPlatform(?:Deploy|Secrets|SecretsManager)-([0-9a-f]{{{LENGTH}}})$"
)


LEGACY_ROLE = re.compile(
    r"arn:aws:iam::(\d{12}):role/action-platform/"
    r"ActionPlatform(?:Deploy|Secrets|SecretsManager)(?:-[0-9a-f]{12})?"
)


def account_behind(role: str) -> str:
    """The account of a role named after a connect stack that had one role for every organization; empty for any other role."""
    found = LEGACY_ROLE.fullmatch(role)

    return found.group(1) if found else ""


def key_of(issuer: str) -> str:
    """The first 12 hexadecimal characters of the SHA-256 of the issuer without its scheme, lowercase, as the connect command computes it; empty without an issuer."""
    host = issuer.strip().rstrip("/").removeprefix("https://").lower()

    return hashlib.sha256(host.encode()).hexdigest()[:LENGTH] if host else ""


def key_in(role: str) -> str:
    """The key a connect stack's role ARN carries; empty for a role made before and for any other role."""
    found = OWN_ROLE.search(role)

    return found.group(1) if found else ""


def suffixed(name: str, key: str) -> str:
    return f"{name}-{key}" if key else name


def own_role(role: str, key: str) -> str:
    """The role the installation's own connect stack made, given the one a stack made before has in the same account; empty for any other role."""
    return suffixed(role, key) if key and CONNECT_ROLE.search(role) else ""
