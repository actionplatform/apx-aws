"""Where a value lives in Parameter Store: `/action-platform/<app>/<scope>/<NAME>`."""

from __future__ import annotations

import re

from action_platform.core.secrets import SecretBackendError, SecretRef

ROOT = "/action-platform"
TAG = "action-platform"
SEGMENT = re.compile(r"[A-Za-z0-9_.-]+")


def segment(value: str, what: str) -> str:
    if not SEGMENT.fullmatch(value):
        raise SecretBackendError(
            f"the {what} {value!r} cannot be part of a parameter name: "
            "letters, digits, '.', '-' and '_' only"
        )

    return value


def prefix(app: str, scope: str) -> str:
    """The path every value of `app` in `scope` sits under, with its trailing slash."""
    return f"{ROOT}/{segment(app, 'app')}/{segment(scope, 'scope')}/"


def name_of(ref: SecretRef) -> str:
    return prefix(ref.app, ref.scope) + segment(ref.name, "name")


def ref_of(name: str, app: str, scope: str) -> SecretRef:
    return SecretRef(app, scope, name.rsplit("/", 1)[-1])


def tags_of(ref: SecretRef) -> dict[str, str]:
    """The labels a parameter carries: who manages it, its app and its scope."""
    return {
        f"{TAG}:managed-by": "action-platform",
        f"{TAG}:app": ref.app,
        f"{TAG}:scope": ref.scope,
    }
