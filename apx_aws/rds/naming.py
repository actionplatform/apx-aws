"""What an instance is called: `ap-<key>-<app>-<scope>-<hash>`. RDS refuses a double hyphen and more than 63 characters, so the readable part is cut and the hash of the whole organization, project, app and scope keeps two databases apart."""

from __future__ import annotations

import hashlib
import re

from action_platform.database_provider import DatabaseSpec

from apx_aws.shared.naming.labels import Labels
from apx_aws.shared.naming.naming import AppRef

HASH = 12
READABLE = 34


def prefix_of(key: str) -> str:
    """What every instance the role of the installation `key` reaches starts with."""
    return f"ap-{key}-"


def identifier_of(spec: DatabaseSpec, key: str) -> str:
    whole = "/".join((spec.organization, spec.project, spec.app, spec.scope))
    readable = re.sub(r"[^a-z0-9]+", "-", f"{spec.app}-{spec.scope}".lower())
    digest = hashlib.sha256(whole.encode()).hexdigest()[:HASH]

    return f"{prefix_of(key)}{readable[:READABLE].strip('-')}-{digest}"


def tags_of(spec: DatabaseSpec, identifier: str) -> dict[str, str]:
    ref = AppRef(spec.organization, spec.project, spec.app)

    return Labels(ref, identifier, spec.scope, "").tags
