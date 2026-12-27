"""The platform's OIDC token as the plugin reads it: its claims and the prefix session tag STS copies from it."""

from __future__ import annotations

import base64
import json

from action_platform.core.context import Context

from apx_aws.shared.naming.grants import ORGANIZATION, Grant, Service
from apx_aws.shared.naming.installation import key_of
from apx_aws.shared.naming.labels import PREFIX_TAG

AUDIENCE = "sts.amazonaws.com"
SESSION_TAGS = "https://aws.amazon.com/tags"


def claims(token: str) -> dict:
    try:
        body = token.split(".")[1]

        return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except (IndexError, ValueError):
        return {}


def prefix_of(token: str) -> str:
    tags = (claims(token).get(SESSION_TAGS) or {}).get("principal_tags") or {}

    return str((tags.get(PREFIX_TAG) or [""])[0])


def key_from(token: str) -> str:
    """The key of the installation that signed `token`; empty when it names no issuer."""
    return key_of(str(claims(token).get("iss") or ""))


def organization_of(token: str) -> str:
    """The organization the token's subject names; empty when it names none."""
    parts = str(claims(token).get("sub") or "").split(":")

    if len(parts) < 2 or parts[0] != "org" or not ORGANIZATION.fullmatch(parts[1]):
        return ""

    return parts[1]


def grant_of(service: Service, token: str) -> Grant | None:
    """The grant `token` asks for on `service`; None when it names no platform or organization."""
    key, organization = key_from(token), organization_of(token)

    return Grant(service, key, organization) if key and organization else None


def tagged_prefix(ctx: Context) -> str:
    """The prefix tag of the token the platform signs for this deploy; empty when nothing signs one here."""
    token = ctx.identity_token(AUDIENCE)

    return prefix_of(token) if token else ""
