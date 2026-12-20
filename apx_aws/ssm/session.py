"""The connection's role, assumed with the platform's OIDC token: the credentials every Parameter Store call is signed with. No AWS key is stored."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from action_platform.core.assume_role import AUDIENCE, denied, subject_of
from action_platform.core.secrets import Identity, SecretBackendError
from botocore.exceptions import BotoCoreError, ClientError

from apx_aws.ssm.settings import SsmSettings

SESSION_NAME = "action-platform-secrets"
DURATION = 3600
MakeClient = Callable[..., Any]


class AwsUnavailable(SecretBackendError):
    """boto3 is not installed: the `aws` extra of action-platform brings it."""


class RoleRefused(SecretBackendError):
    """STS refused to assume the connection's role with the platform's token."""


def boto3_client(service: str, **kwargs: Any) -> Any:
    try:
        import boto3
    except ImportError as e:
        raise AwsUnavailable(
            "the aws-ssm backend needs boto3: pip install 'action-platform[aws]'"
        ) from e

    return boto3.client(service, **kwargs)


def refusal(text: str, token: str, role: str) -> str:
    if not denied(f"AssumeRoleWithWebIdentity {text}"):
        return f"STS could not assume {role}: {text}"

    return (
        f"{role} does not trust the token's sub {subject_of(token) or '(none)'}: "
        "add the organization to the secrets connect stack's Organizations"
    )


class AssumedRole:
    def __init__(
        self,
        settings: SsmSettings,
        identity: Identity | None,
        make: MakeClient = boto3_client,
    ) -> None:
        self.settings = settings
        self.identity = identity
        self.make = make
        self._clients: dict[str, Any] = {}

    def token(self) -> str:
        if self.identity is None:
            raise RoleRefused(
                "the platform cannot sign an identity token here, so it cannot "
                "assume the connection's role"
            )

        return self.identity(AUDIENCE)

    def credentials(self) -> dict[str, str]:
        token = self.token()
        sts = self.make("sts", region_name=self.settings.region)

        try:
            answer = sts.assume_role_with_web_identity(
                RoleArn=self.settings.role,
                RoleSessionName=SESSION_NAME,
                WebIdentityToken=token,
                DurationSeconds=DURATION,
            )
        except (BotoCoreError, ClientError) as e:
            raise RoleRefused(refusal(str(e), token, self.settings.role)) from e

        found = answer.get("Credentials") or {}

        return {
            "aws_access_key_id": found["AccessKeyId"],
            "aws_secret_access_key": found["SecretAccessKey"],
            "aws_session_token": found["SessionToken"],
        }

    def client(self, service: str) -> Any:
        if service not in self._clients:
            self._clients[service] = self.make(
                service, region_name=self.settings.region, **self.credentials()
            )

        return self._clients[service]
