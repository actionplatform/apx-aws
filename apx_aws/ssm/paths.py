"""Where a value lives in Parameter Store: `<root>/<app>/<scope>/<NAME>`. The root is `/action-platform-<key>` for a role that carries its installation's key and `/action-platform` for any other, so neither role reaches the other's parameters."""

from __future__ import annotations

import re

from action_platform.core.secrets import SecretBackendError, SecretRef

from apx_aws.shared.naming.installation import key_in, suffixed

ROOT = "/action-platform"
TAG = "action-platform"
SEGMENT = re.compile(r"[A-Za-z0-9_.-]+")


def root_of(role: str) -> str:
    """The path every parameter `role` reaches sits under."""
    return suffixed(ROOT, key_in(role))


def segment(value: str, what: str) -> str:
    if not SEGMENT.fullmatch(value):
        raise SecretBackendError(
            f"the {what} {value!r} cannot be part of a parameter name: "
            "letters, digits, '.', '-' and '_' only"
        )

    return value


def prefix(app: str, scope: str, root: str = ROOT) -> str:
    """The path every value of `app` in `scope` sits under, with its trailing slash."""
    return f"{root}/{segment(app, 'app')}/{segment(scope, 'scope')}/"


def name_of(ref: SecretRef, root: str = ROOT) -> str:
    return prefix(ref.app, ref.scope, root) + segment(ref.name, "name")


def ref_of(name: str, app: str, scope: str) -> SecretRef:
    return SecretRef(app, scope, name.rsplit("/", 1)[-1])


def tags_of(ref: SecretRef) -> dict[str, str]:
    """The labels a parameter carries: who manages it, its app and its scope."""
    return {
        f"{TAG}:managed-by": "action-platform",
        f"{TAG}:app": ref.app,
        f"{TAG}:scope": ref.scope,
    }
