"""What an instance is called: `ap-<key>-<org hash>-<app>-<scope>-<hash>`. RDS refuses a double hyphen and more than 63 characters, so the readable part is cut and the hash of the whole organization, project, app and scope keeps two databases apart."""

from __future__ import annotations

import re

from action_platform.database_provider import DatabaseSpec

from apx_aws.shared.naming.grants import digest_of
from apx_aws.shared.naming.labels import Labels
from apx_aws.shared.naming.naming import AppRef

HASH = 12
READABLE = 25


def prefix_of(key: str, organization: str) -> str:
    """What every instance the organization's role creates on the installation `key` starts with."""
    return f"ap-{key}-{digest_of(organization, 8)}-"


def identifier_of(spec: DatabaseSpec, key: str) -> str:
    whole = "/".join((spec.organization, spec.project, spec.app, spec.scope))
    readable = re.sub(r"[^a-z0-9]+", "-", f"{spec.app}-{spec.scope}".lower())
    digest = digest_of(whole, HASH)

    return (
        f"{prefix_of(key, spec.organization)}{readable[:READABLE].strip('-')}-{digest}"
    )


def tags_of(spec: DatabaseSpec, identifier: str) -> dict[str, str]:
    ref = AppRef(spec.organization, spec.project, spec.app)

    return Labels(ref, identifier, spec.scope, "").tags
