"""Secrets Manager calls, AWS errors turned into `SecretBackendError` without the value."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from typing import Any

from action_platform.core.secrets import SecretBackendError
from botocore.exceptions import BotoCoreError, ClientError

from apx_aws.shared.secrets.errors import code_of, failure

NOT_FOUND = "ResourceNotFoundException"
EXISTS = "ResourceExistsException"
INVALID = "InvalidRequestException"
RECOVERY_DAYS = 30
ATTEMPTS = 5
DELAY = 1.0
PAGE = 100


class SecretStore:
    def __init__(
        self, client: Any, sleep: Callable[[float], None] = time.sleep
    ) -> None:
        self.client = client
        self.sleep = sleep

    def put(self, name: str, value: str, tags: dict[str, str] | None = None) -> str:
        """Write `value`, creating the secret or restoring one scheduled for deletion."""
        for left in reversed(range(ATTEMPTS)):
            try:
                return self._write(name, value, tags or {})
            except (BotoCoreError, ClientError) as e:
                if not left or code_of(e) not in (INVALID, EXISTS):
                    raise failure("PutSecretValue", name, e) from e

                if code_of(e) == INVALID:
                    self._restore(name, e)
                    self.sleep(DELAY)

        raise SecretBackendError(f"PutSecretValue {name}: no attempt was made")

    def get(self, name: str) -> str | None:
        try:
            answer = self.client.get_secret_value(SecretId=name)
        except (BotoCoreError, ClientError) as e:
            if self._absent(name, e):
                return None

            raise failure("GetSecretValue", name, e) from e

        value = answer.get("SecretString")

        if value is None:
            raise SecretBackendError(f"{name} holds a binary value, not a text one")

        return str(value)

    def delete(self, name: str, force: bool = False) -> bool:
        """Schedule the deletion, or delete at once with `force`; False when there was nothing to delete."""
        window: dict[str, Any] = (
            {"ForceDeleteWithoutRecovery": True}
            if force
            else {"RecoveryWindowInDays": RECOVERY_DAYS}
        )

        try:
            self.client.delete_secret(SecretId=name, **window)
        except (BotoCoreError, ClientError) as e:
            if self._absent(name, e):
                return False

            raise failure("DeleteSecret", name, e) from e

        return True

    def describe(self, name: str) -> dict[str, Any] | None:
        """The secret's description; None when there is none or it is scheduled for deletion."""
        try:
            found: dict[str, Any] = self.client.describe_secret(SecretId=name)
        except (BotoCoreError, ClientError) as e:
            if code_of(e) == NOT_FOUND:
                return None

            raise failure("DescribeSecret", name, e) from e

        return None if found.get("DeletedDate") else found

    def under(self, path: str) -> Iterator[dict[str, Any]]:
        """The secrets right under `path`, every page, values left unread."""
        args: dict[str, Any] = {
            "Filters": [{"Key": "name", "Values": [path]}],
            "MaxResults": PAGE,
        }

        while True:
            try:
                answer = self.client.list_secrets(**args)
            except (BotoCoreError, ClientError) as e:
                raise failure("ListSecrets", path, e) from e

            for found in answer.get("SecretList") or []:
                name = str(found["Name"])

                if name.startswith(path) and "/" not in name[len(path) :]:
                    yield found

            token = answer.get("NextToken")

            if not token:
                return

            args["NextToken"] = token

    def _write(self, name: str, value: str, tags: dict[str, str]) -> str:
        try:
            answer = self.client.put_secret_value(SecretId=name, SecretString=value)
        except ClientError as e:
            if code_of(e) != NOT_FOUND:
                raise

            answer = self.client.create_secret(
                Name=name,
                SecretString=value,
                Tags=[{"Key": k, "Value": v} for k, v in tags.items()],
            )

        return str(answer.get("VersionId") or "")

    def _restore(self, name: str, refused: Exception) -> None:
        try:
            if self.client.describe_secret(SecretId=name).get("DeletedDate"):
                self.client.restore_secret(SecretId=name)
        except (BotoCoreError, ClientError) as e:
            if code_of(e) != NOT_FOUND:
                raise failure("RestoreSecret", name, e) from refused

    def _absent(self, name: str, error: Exception) -> bool:
        if code_of(error) == NOT_FOUND:
            return True

        return code_of(error) == INVALID and self.describe(name) is None
