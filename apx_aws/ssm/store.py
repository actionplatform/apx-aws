"""Parameter Store calls on `SecureString` parameters, AWS errors turned into `SecretBackendError` without the value."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from typing import Any

from action_platform.core.secrets import SecretBackendError
from botocore.exceptions import BotoCoreError, ClientError

NOT_FOUND = "ParameterNotFound"
PAGE = 50
log = logging.getLogger(__name__)


def code_of(error: Exception) -> str:
    response = getattr(error, "response", None) or {}

    return str((response.get("Error") or {}).get("Code") or "")


def failure(action: str, name: str, error: Exception) -> SecretBackendError:
    code = code_of(error) or type(error).__name__
    message = (
        (getattr(error, "response", None) or {}).get("Error", {}).get("Message", "")
    )

    return SecretBackendError(f"{action} {name}: {code} {message}".strip())


class ParameterStore:
    def __init__(self, ssm: Any, tier: str) -> None:
        self.ssm = ssm
        self.tier = tier

    def put(self, name: str, value: str, tags: dict[str, str] | None = None) -> int:
        try:
            answer = self.ssm.put_parameter(
                Name=name,
                Value=value,
                Type="SecureString",
                Overwrite=True,
                Tier=self.tier,
            )
        except (BotoCoreError, ClientError) as e:
            raise failure("PutParameter", name, e) from e

        if tags:
            self.label(name, tags)

        return int(answer.get("Version") or 0)

    def label(self, name: str, tags: dict[str, str]) -> None:
        """`tags` set on the parameter `name`; a refused call is logged and the value stays written."""
        try:
            self.ssm.add_tags_to_resource(
                ResourceType="Parameter",
                ResourceId=name,
                Tags=[{"Key": k, "Value": v} for k, v in tags.items()],
            )
        except (BotoCoreError, ClientError) as e:
            log.warning(
                "%s keeps its tags: %s", name, failure("AddTagsToResource", name, e)
            )

    def get(self, name: str) -> str | None:
        try:
            answer = self.ssm.get_parameter(Name=name, WithDecryption=True)
        except (BotoCoreError, ClientError) as e:
            if code_of(e) == NOT_FOUND:
                return None

            raise failure("GetParameter", name, e) from e

        return str(answer["Parameter"]["Value"])

    def delete(self, name: str) -> bool:
        try:
            self.ssm.delete_parameter(Name=name)
        except (BotoCoreError, ClientError) as e:
            if code_of(e) == NOT_FOUND:
                return False

            raise failure("DeleteParameter", name, e) from e

        return True

    def describe(self, name: str) -> dict[str, Any] | None:
        found = list(self._describe([{"Key": "Name", "Values": [name]}], name))

        return found[0] if found else None

    def under(self, path: str) -> Iterator[dict[str, Any]]:
        """The parameters right under `path`, every page, values left unread."""
        filters = [{"Key": "Path", "Option": "OneLevel", "Values": [path.rstrip("/")]}]

        yield from self._describe(filters, path)

    def _describe(
        self, filters: list[dict[str, Any]], what: str
    ) -> Iterator[dict[str, Any]]:
        args: dict[str, Any] = {"ParameterFilters": filters, "MaxResults": PAGE}

        while True:
            try:
                answer = self.ssm.describe_parameters(**args)
            except (BotoCoreError, ClientError) as e:
                raise failure("DescribeParameters", what, e) from e

            yield from answer.get("Parameters") or []

            token = answer.get("NextToken")

            if not token:
                return

            args["NextToken"] = token
