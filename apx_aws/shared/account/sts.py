"""The platform's OIDC token traded at STS for temporary credentials."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from action_platform.core.assume_role import denied
from action_platform.core.exception import DeployError

from apx_aws.shared.account.keys import explained, patiently, unread
from apx_aws.shared.account.session import grant_of, key_from
from apx_aws.shared.naming.grants import Service
from apx_aws.shared.naming.installation import account_behind, own_role
from apx_aws.shared.runtime import shell

Assume = Callable[[str], dict[str, str]]


def exchange(
    token: str, role_arn: str, session_name: str, region: str | None
) -> dict[str, str]:
    """`token` traded at STS for temporary credentials of `role_arn`, asked again while STS cannot read the platform's keys."""
    try:
        data = patiently(lambda: requested(token, role_arn, session_name, region))
    except DeployError as e:
        if not unread(str(e)):
            raise

        raise DeployError(explained(str(e))) from e

    creds = data.get("Credentials") or {}

    if not creds.get("AccessKeyId"):
        raise DeployError(
            f"assume-role-with-web-identity gave no credentials for {role_arn}"
        )

    return {
        "AWS_ACCESS_KEY_ID": creds["AccessKeyId"],
        "AWS_SECRET_ACCESS_KEY": creds["SecretAccessKey"],
        "AWS_SESSION_TOKEN": creds["SessionToken"],
    }


def requested(
    token: str, role_arn: str, session_name: str, region: str | None
) -> dict[str, Any]:
    return shell.aws(
        "sts",
        "assume-role-with-web-identity",
        "--role-arn",
        role_arn,
        "--role-session-name",
        session_name,
        "--web-identity-token",
        token,
        "--duration-seconds",
        "3600",
        region=region,
        env={
            k: v
            for k, v in shell.tool_env().items()
            if not k.startswith("AWS_ACCESS") and k != "AWS_SESSION_TOKEN"
        },
    )


def roles_for(role: str, token: str, service: Service) -> tuple[str, ...]:
    """The roles to try for a connected `role`: the grant's own, then `role` and the one a stack made before has for this platform. Any other role is the only one."""
    account = account_behind(role)

    if not account:
        return (role,)

    grant = grant_of(service, token)
    found = (
        grant.arn(account) if grant else "",
        role,
        own_role(role, key_from(token)),
    )

    return tuple(name for name in found if name)


def assumed(roles: tuple[str, ...], assume: Assume) -> tuple[str, dict]:
    """The first of `roles` that trusts the token, and its credentials; any other failure stops."""
    refusals: list[DeployError] = []

    for role in roles:
        try:
            return role, assume(role)
        except DeployError as e:
            if not denied(str(e)):
                raise

            refusals.append(e)

    if len(roles) == 1:
        raise refusals[0]

    raise DeployError(
        f"{refusals[-1]} (none of {', '.join(roles)} trusts it)"
    ) from refusals[-1]
