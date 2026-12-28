"""A secrets connection's role, assumed with the platform's OIDC token: the credentials every call of a secrets backend is signed with. No AWS key is stored."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

from action_platform.core.assume_role import AUDIENCE, denied, subject_of
from action_platform.core.secrets import Identity, SecretBackendError
from botocore.exceptions import BotoCoreError, ClientError

from apx_aws.shared.account.keys import explained, patiently
from apx_aws.shared.account.session import key_from
from apx_aws.shared.naming.installation import own_role

SESSION_NAME = "action-platform-secrets"
DURATION = 3600
MakeClient = Callable[..., Any]
Roles = Callable[[str], tuple[str, ...]]


class RoleSettings(Protocol):
    @property
    def role(self) -> str: ...

    @property
    def region(self) -> str: ...


class AwsUnavailable(SecretBackendError):
    """boto3 is not installed: the `aws` extra of action-platform brings it."""


class RoleRefused(SecretBackendError):
    """STS refused to assume the connection's role with the platform's token; `denied` says the role does not trust it."""

    def __init__(self, message: str, denied: bool = False) -> None:
        super().__init__(message)
        self.denied = denied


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
        return f"STS could not assume {role}: {explained(text)}"

    return (
        f"{role} does not trust the token's sub {subject_of(token) or '(none)'}: "
        "run Connect AWS again from this organization"
    )


def legacy_roles(role: str) -> Roles:
    """`role`, then the one this platform's stack made before has in the same account."""

    def roles(token: str) -> tuple[str, ...]:
        own = own_role(role, key_from(token))

        return (role, own) if own else (role,)

    return roles


class AssumedRole:
    """`role` is the one that answered: the first of `roles` for the platform's token that AWS let it assume."""

    def __init__(
        self,
        settings: RoleSettings,
        identity: Identity | None,
        make: MakeClient = boto3_client,
        roles: Roles | None = None,
    ) -> None:
        self.settings = settings
        self.identity = identity
        self.make = make
        self.role = settings.role
        self.roles = roles or legacy_roles(settings.role)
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
        roles = self.roles(token)

        for index, role in enumerate(roles):
            try:
                found = self._assume(sts, role, token)
            except (BotoCoreError, ClientError) as e:
                if refused(str(e)) and index + 1 < len(roles):
                    continue

                raise self._refusal(str(e), token, roles[: index + 1]) from e

            self.role = role

            return found

        raise RoleRefused("the connection names no role to assume")

    def _refusal(self, text: str, token: str, asked: tuple[str, ...]) -> RoleRefused:
        denial = refused(text)
        tried = asked[-1]

        if denial and len(asked) > 1:
            tried = f"{asked[0]} (or {', '.join(asked[1:])})"

        return RoleRefused(refusal(text, token, tried), denial)

    def _assume(self, sts: Any, role: str, token: str) -> dict[str, str]:
        answer = patiently(
            lambda: sts.assume_role_with_web_identity(
                RoleArn=role,
                RoleSessionName=SESSION_NAME,
                WebIdentityToken=token,
                DurationSeconds=DURATION,
            )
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
