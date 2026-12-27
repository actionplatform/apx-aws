"""Which AWS identity a deploy acts as, in order: a role the repository names (`[deploy] role_arn`), the organization's connected account, the AWS CLI's own chain. Every one without an access key: the first two exchange the platform's OIDC token at STS."""

from __future__ import annotations

import inspect

from action_platform.core.context import Context
from action_platform.core.exception import ActionPlatformError, DeployError
from action_platform.plugins import hosted
from action_platform.remote.client import Remote
from action_platform.remote.link import linked

from apx_aws.shared.abc import Access, AccountSpec, Credentials
from apx_aws.shared.account.session import AUDIENCE
from apx_aws.shared.account.sts import assumed, exchange, roles_for
from apx_aws.shared.runtime import shell


class CliChain(Credentials):
    """The caller's own: `aws sso login`, a profile, an instance role — a machine's only; on the hosted platform it would be the worker's."""

    def access(self, spec: AccountSpec) -> Access:
        if hosted():
            raise DeployError(
                "no AWS identity for this app: connect the organization's AWS account "
                "in the AWS Lambda plugin, or set [deploy] role_arn"
            )

        return Access(env=None)


class OwnRole(Credentials):
    """`[deploy] role_arn`, assumed with the platform's token."""

    def __init__(self, ctx: Context) -> None:
        self.ctx = ctx

    def access(self, spec: AccountSpec) -> Access:
        granted = assume_role(
            self.ctx,
            spec.options.role_arn or "",
            spec.options.session_name,
            spec.region,
        )

        return Access(env=with_region(shell.tool_env(granted), spec.region))


class ConnectedAccount(Credentials):
    """The connect stack's deploy role, assumed with the platform's token for this app — whose session tag is the app's prefix."""

    def __init__(self, ctx: Context) -> None:
        self.ctx = ctx

    def access(self, spec: AccountSpec) -> Access:
        assert spec.connected is not None
        connected = spec.connected
        connected.role, granted = assumed(
            roles_for(connected.role, token_for(self.ctx), connected.service),
            lambda role: assume_role(
                self.ctx, role, spec.options.session_name, spec.region
            ),
        )

        return Access(
            env=with_region(shell.tool_env(granted), spec.region),
            deploy_role=connected.role,
        )


def with_region(env: dict[str, str], region: str | None) -> dict[str, str]:
    """`env` with `AWS_DEFAULT_REGION` and `AWS_REGION` set to the resolved region, so `aws` and `sam` find it without a flag."""
    if not region:
        return env

    return {**env, "AWS_DEFAULT_REGION": region, "AWS_REGION": region}


def credentials_for(ctx: Context, spec: AccountSpec) -> Credentials:
    if spec.connected:
        return ConnectedAccount(ctx)

    if spec.options.role_arn:
        return OwnRole(ctx)

    return CliChain()


def assume_role(
    ctx: Context, role_arn: str, session_name: str, region: str | None
) -> dict[str, str]:
    """Temporary credentials for `role_arn` from an OIDC token."""
    return exchange(token_for(ctx), role_arn, session_name, region)


def token_for(ctx: Context) -> str:
    """The platform's token for a deploy it runs, one from the platform the CLI is logged in to otherwise."""
    token = ctx.identity_token(AUDIENCE)

    if token is None:
        try:
            token = platform_token(ctx)
        except ActionPlatformError as e:
            raise DeployError(
                f"role_arn is set but nothing can sign an identity token here: {e}. "
                "Deploy from the platform, or log in with `action-platform login`."
            ) from e

    return token


def platform_token(ctx: Context) -> str:
    """A token from the platform the CLI is logged in to, asked with the arguments the installed client takes."""
    remote = Remote.from_credentials()
    accepted = inspect.signature(remote.identity_token).parameters

    if "project_id" not in accepted:
        return remote.identity_token(AUDIENCE)["token"]

    if "scope" in accepted and not ctx.stage:
        raise ActionPlatformError("the deploy names no scope to sign a token for")

    project_id, app_id = platform_ids(ctx)
    known = {
        "project_id": project_id,
        "app_id": app_id,
        "scope": ctx.stage,
        "version": ctx.tag or None,
    }
    arguments = {name: value for name, value in known.items() if name in accepted}

    return remote.identity_token(AUDIENCE, **arguments)["token"]


def platform_ids(ctx: Context) -> tuple[str, str]:
    """The ids of the checkout's project and app on the platform."""
    link = linked(ctx.repo_root)

    if link is None:
        raise ActionPlatformError("this checkout is no app on the platform")

    for project in link.remote.projects():
        for app in project.apps:
            if app.registry_id == link.app.id:
                return project.id, app.id

    raise ActionPlatformError(f"{link.app.name} has no project on {link.server}")
