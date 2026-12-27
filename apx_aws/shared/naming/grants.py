"""AWS permissions, organized as platform > organization > service > type: each grant has its own connect stack, role and policy."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

ORGANIZATION = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
ROLE_ARN = re.compile(
    r"arn:aws:iam::\d{12}:role/action-platform/([0-9a-f]{12})/([a-z0-9-]+)/([a-z]+)/ap-[\w-]+"
)
STACK = "action-platform"
WHOLE = 25
CUT = 18


def digest_of(value: str, length: int) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:length]


@dataclass(frozen=True)
class Service:
    name: str
    kind: str

    @property
    def slug(self) -> str:
        return f"{self.name}-{self.kind}"


LAMBDA = Service("lambda", "deploy")
AMPLIFY = Service("amplify", "deploy")
SSM = Service("ssm", "secrets")
SECRETS_MANAGER = Service("secretsmanager", "secrets")
RDS = Service("rds", "database")


@dataclass(frozen=True)
class Grant:
    """One platform's permission for one organization on one service."""

    service: Service
    key: str
    organization: str

    @property
    def code(self) -> str:
        """The organization as a role name holds it: whole, or cut and told apart by its hash, so the name stays within IAM's 64 characters."""
        if len(self.organization) <= WHOLE:
            return self.organization

        return f"{self.organization[:CUT]}-{digest_of(self.organization, 6)}"

    @property
    def role_name(self) -> str:
        return f"ap-{self.key}-{self.code}-{self.service.slug}"

    @property
    def path(self) -> str:
        return f"/action-platform/{self.key}/{self.organization}/{self.service.name}/"

    @property
    def stack(self) -> str:
        return f"{STACK}-{self.key}-{self.organization}-{self.service.slug}"

    @property
    def root(self) -> str:
        """The path the values of a secrets grant sit under, without a leading slash."""
        return f"ap-{self.key}/{self.organization}/{self.service.name}"

    def arn(self, account: str) -> str:
        return f"arn:aws:iam::{account}:role{self.path}{self.role_name}"

    def boundary(self, account: str) -> str:
        return f"arn:aws:iam::{account}:policy{self.path}ap-{self.key}-{self.code}-{self.service.name}-boundary"


def granted_in(role: str) -> Grant | None:
    """The grant a role ARN of a connect stack stands for; None for any other role."""
    found = ROLE_ARN.fullmatch(role)

    if found is None:
        return None

    key, organization, name = found.groups()

    for service in (LAMBDA, AMPLIFY, SSM, SECRETS_MANAGER, RDS):
        if service.name == name:
            return Grant(service, key, organization)

    return None
