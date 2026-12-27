"""Where a value lives: `<root>/<app>/<scope>/<NAME>`. The root carries the installation's key for a role that carries it, so no platform reaches another's values."""

from __future__ import annotations

import re
from dataclasses import dataclass

from action_platform.core.secrets import SecretBackendError, SecretRef

from apx_aws.shared.naming.installation import key_in, suffixed

TAG = "action-platform"
SEGMENT = re.compile(r"[A-Za-z0-9_.-]+")


def ref_of(name: str, app: str, scope: str) -> SecretRef:
    return SecretRef(app, scope, name.rsplit("/", 1)[-1])


def tags_of(ref: SecretRef) -> dict[str, str]:
    """The labels a value carries: who manages it, its app and its scope."""
    return {
        f"{TAG}:managed-by": "action-platform",
        f"{TAG}:app": ref.app,
        f"{TAG}:scope": ref.scope,
    }


@dataclass(frozen=True)
class Layout:
    """`base` is the root of a role without a key; `kind` is what the store calls one value."""

    base: str
    kind: str

    def root_of(self, role: str) -> str:
        """The path every value `role` reaches sits under."""
        return suffixed(self.base, key_in(role))

    def segment(self, value: str, what: str) -> str:
        if not SEGMENT.fullmatch(value):
            raise SecretBackendError(
                f"the {what} {value!r} cannot be part of a {self.kind} name: "
                "letters, digits, '.', '-' and '_' only"
            )

        return value

    def prefix(self, app: str, scope: str, root: str = "") -> str:
        """The path every value of `app` in `scope` sits under, with its trailing slash."""
        return (
            f"{root or self.base}/{self.segment(app, 'app')}/"
            f"{self.segment(scope, 'scope')}/"
        )

    def name_of(self, ref: SecretRef, root: str = "") -> str:
        return self.prefix(ref.app, ref.scope, root) + self.segment(ref.name, "name")
