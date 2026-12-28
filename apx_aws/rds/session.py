"""The connection's role, assumed with the platform's OIDC token: the credentials every RDS call is signed with. No AWS key is stored."""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from typing import Any

from action_platform.core.assume_role import denied, subject_of
from action_platform.database_provider import DatabaseProviderError
from botocore.exceptions import BotoCoreError, ClientError

from apx_aws.rds.settings import RdsSettings
from apx_aws.shared.account.keys import explained, patiently
from apx_aws.shared.account.session import AUDIENCE, key_from, organization_of
from apx_aws.shared.naming.grants import RDS, Grant

SESSION_NAME = "action-platform-databases"
ROLE = "arn:aws:iam::{account}:role/action-platform/ActionPlatformDatabases-{key}"
DURATION = 3600
Identity = Callable[[str], str]
MakeClient = Callable[..., Any]


class RoleRefused(DatabaseProviderError):
    """STS refused to assume the connection's role with the platform's token."""


def boto3_client(service: str, **kwargs: Any) -> Any:
    import boto3

    return boto3.client(service, **kwargs)


class AssumedRole:
    """The organization's database role in the connection's account, else the one a stack made before gave the whole platform; `arn` is the one to ask first until one answers."""

    def __init__(
        self,
        settings: RdsSettings,
        identity: Identity | None,
        make: MakeClient = boto3_client,
    ) -> None:
        self.settings = settings
        self.identity = identity
        self.make = make
        self._token = ""
        self._role = ""
        self._credentials: dict[str, str] = {}
        self._clients: dict[tuple[str, str], Any] = {}

    @property
    def token(self) -> str:
        if not self._token:
            if self.identity is None:
                raise RoleRefused(
                    "the platform signs no identity token for database providers "
                    "here, so it cannot assume the connection's role"
                )

            self._token = self.identity(AUDIENCE)

        return self._token

    @property
    def key(self) -> str:
        key = key_from(self.token)

        if not key:
            raise RoleRefused("the platform's identity token names no issuer")

        return key

    @property
    def organization(self) -> str:
        organization = organization_of(self.token)

        if not organization:
            raise RoleRefused("the platform's identity token names no organization")

        return organization

    @property
    def arn(self) -> str:
        grant = Grant(RDS, self.key, self.organization)

        return self._role or grant.arn(self.settings.account)

    @property
    def credentials(self) -> dict[str, str]:
        if not self._credentials:
            self._credentials = self._assume()

        return self._credentials

    def client(self, service: str, region: str = "") -> Any:
        """A client of `service` in `region`, the connection's own when none is named."""
        place = (service, region or self.settings.region)

        if place not in self._clients:
            self._clients[place] = self.make(
                service, region_name=place[1], **self.credentials
            )

        return self._clients[place]

    def _assume(self) -> dict[str, str]:
        roles = (self.arn, ROLE.format(account=self.settings.account, key=self.key))
        sts = self.make("sts", region_name=self.settings.region)

        for index, role in enumerate(roles):
            try:
                answer = patiently(partial(self._ask, sts, role))
            except (BotoCoreError, ClientError) as e:
                if denied(f"AssumeRoleWithWebIdentity {e}") and index + 1 < len(roles):
                    continue

                raise RoleRefused(self._refusal(" or ".join(roles), str(e))) from e

            self._role = role
            found = answer["Credentials"]

            return {
                "aws_access_key_id": found["AccessKeyId"],
                "aws_secret_access_key": found["SecretAccessKey"],
                "aws_session_token": found["SessionToken"],
            }

        raise RoleRefused("the connection names no role to assume")

    def _ask(self, sts: Any, role: str) -> dict[str, Any]:
        return sts.assume_role_with_web_identity(
            RoleArn=role,
            RoleSessionName=SESSION_NAME,
            WebIdentityToken=self.token,
            DurationSeconds=DURATION,
        )

    def _refusal(self, role: str, text: str) -> str:
        if not denied(f"AssumeRoleWithWebIdentity {text}"):
            return f"STS could not assume {role}: {explained(text)}"

        return (
            f"{role} does not trust the token's sub {subject_of(self.token) or '(none)'}: "
            "run the connection's command in AWS CloudShell from this organization"
        )
