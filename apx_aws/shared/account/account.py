"""The organization's connected account: its deploy role and the app's prefix."""

from __future__ import annotations

import re
from dataclasses import dataclass

from action_platform.core.context import Context
from action_platform.core.exception import DeployError

from apx_aws.shared.account.session import tagged_prefix
from apx_aws.shared.naming.env import app_in
from apx_aws.shared.naming.grants import LAMBDA, Service, granted_in
from apx_aws.shared.naming.installation import key_in, suffixed
from apx_aws.shared.naming.naming import AppRef, Prefix, prefix_for

BOUNDARY = "policy/action-platform/ActionPlatformAppBoundary"


@dataclass
class Connected:
    """The organization's connected account: the deploy role its connect stack made (the installation's own once AWS refused the one named before), and the app's prefix every resource is scoped by — the old `ap-<org>-<project>-<app>` for a stack made before, which keeps its name."""

    role: str
    naming: Prefix
    service: Service = LAMBDA

    @property
    def prefix(self) -> str:
        return self.naming.value

    @property
    def legacy(self) -> bool:
        return self.naming.legacy

    @property
    def account(self) -> str:
        return self.role.split(":")[4] if self.role.count(":") >= 5 else ""

    @property
    def boundary(self) -> str:
        """The boundary the role's connect stack made with it."""
        grant = granted_in(self.role)

        if grant:
            return grant.boundary(self.account)

        return f"arn:aws:iam::{self.account}:{suffixed(BOUNDARY, key_in(self.role))}"

    @property
    def role_path(self) -> str:
        return role_path(self.prefix)


def role_path(prefix: str) -> str:
    """Where a connected account keeps an app's execution roles: CloudFormation cuts a generated role name to 64 characters, which can drop the prefix from it, so the app's roles are told apart by their IAM path instead."""
    return f"/action-platform/{prefix}/"


def connected_account(
    ctx: Context, role: str, app: str | None, service: Service = LAMBDA
) -> Connected:
    """The deploy role, and the prefix the platform's token carries for the app: the old one for its resources made before, `ap-<org>--<app>-` otherwise."""
    named = app_in(ctx, app)
    ref = AppRef.parse(named)

    if ref is None:
        raise DeployError(
            f"the organization's AWS account is connected, but the app is not known as <org>/<project>/<app> (got {named!r}): deploy from the platform"
        )

    return Connected(
        role=deploy_role_of(role),
        naming=prefix_for(ref, tagged_prefix(ctx)),
        service=service,
    )


def deploy_role_of(value: str) -> str:
    """The deploy role the connect stack made, from the account ID or the role's ARN."""
    account = value.strip()

    if re.fullmatch(r"\d{12}", account):
        return f"arn:aws:iam::{account}:role/action-platform/ActionPlatformDeploy"

    return account
