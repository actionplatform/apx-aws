"""The platform's OIDC token traded at STS for temporary credentials."""

from __future__ import annotations

from action_platform.core.exception import DeployError

from apx_aws.shared.runtime import shell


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
