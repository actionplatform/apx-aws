"""The platform's OIDC token traded at STS for temporary credentials."""

from __future__ import annotations

from collections.abc import Callable

from action_platform.core.assume_role import denied
from action_platform.core.exception import DeployError

from apx_aws.shared.naming.installation import own_role
from apx_aws.shared.runtime import shell

Assume = Callable[[str], dict[str, str]]


def exchange(
    token: str, role_arn: str, session_name: str, region: str | None
) -> dict[str, str]:
    """`token` traded at STS for temporary credentials of `role_arn`."""
    data = shell.aws(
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


def assumed(role: str, key: Callable[[], str], assume: Assume) -> tuple[str, dict]:
    """The role that trusts the token and its credentials: `role`, else the one the installation's own connect stack made in the same account. `key` is asked only after AWS refused `role`."""
    try:
        return role, assume(role)
    except DeployError as e:
        own = own_role(role, key()) if denied(str(e)) else ""

        if not own:
            raise

        refused = e

    try:
        return own, assume(own)
    except DeployError as e:
        if not denied(str(e)):
            raise

        raise DeployError(f"{refused} (neither {role} nor {own} trusts it)") from e
