"""A secrets connection's role, assumed with the platform's OIDC token: the credentials every call of a secrets backend is signed with. No AWS key is stored."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

from action_platform.core.assume_role import AUDIENCE, denied, subject_of
from action_platform.core.secrets import Identity, SecretBackendError
from botocore.exceptions import BotoCoreError, ClientError

from apx_aws.shared.account.session import key_from
from apx_aws.shared.naming.installation import own_role

SESSION_NAME = "action-platform-secrets"
DURATION = 3600
MakeClient = Callable[..., Any]


class RoleSettings(Protocol):
    @property
    def role(self) -> str: ...

    @property
    def region(self) -> str: ...


class AwsUnavailable(SecretBackendError):
    """boto3 is not installed: the `aws` extra of action-platform brings it."""


class RoleRefused(SecretBackendError):
    """STS refused to assume the connection's role with the platform's token."""


def boto3_client(service: str, **kwargs: Any) -> Any:
    try:
        import boto3
    except ImportError as e:
        raise AwsUnavailable(
            "the AWS secrets backends need boto3: pip install apx-aws"
        ) from e

    return boto3.client(service, **kwargs)


def refused(text: str) -> bool:
    return denied(f"AssumeRoleWithWebIdentity {text}")


def refusal(text: str, token: str, role: str) -> str:
    if not refused(text):
        return f"STS could not assume {role}: {text}"

    return (
        f"{role} does not trust the token's sub {subject_of(token) or '(none)'}: "
        "add the organization to the secrets connect stack's Organizations"
    )


class AssumedRole:
    """`role` is the one that answered: the settings' own, else, once AWS refused it, the one this installation's connect stack made in the same account."""

    def __init__(
        self,
        settings: RoleSettings,
        identity: Identity | None,
        make: MakeClient = boto3_client,
    ) -> None:
        self.settings = settings
        self.identity = identity
        self.make = make
        self.role = settings.role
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
            return self._assume(sts, self.role, token)
        except (BotoCoreError, ClientError) as e:
            own = own_role(self.role, key_from(token)) if refused(str(e)) else ""

            if not own:
                raise RoleRefused(refusal(str(e), token, self.role)) from e

        try:
            found = self._assume(sts, own, token)
        except (BotoCoreError, ClientError) as e:
            tried = f"{self.role} (or {own})" if refused(str(e)) else own

            raise RoleRefused(refusal(str(e), token, tried)) from e

        self.role = own

        return found

    def _assume(self, sts: Any, role: str, token: str) -> dict[str, str]:
        answer = sts.assume_role_with_web_identity(
            RoleArn=role,
            RoleSessionName=SESSION_NAME,
            WebIdentityToken=token,
            DurationSeconds=DURATION,
        )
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
