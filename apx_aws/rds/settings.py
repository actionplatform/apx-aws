"""What an `aws-rds` connection names: the account whose connect stack made the role the platform assumes, the region, the instance class and where in the network the instances go."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from action_platform.database_provider import DatabaseProviderError

ACCOUNT = re.compile(r"\d{12}")
REGION = re.compile(r"[a-z]{2}(-[a-z]+)+-\d")
INSTANCE_CLASS = re.compile(r"db\.[a-z0-9-]+\.[a-z0-9]+")
SUBNET_GROUP = re.compile(r"[A-Za-z0-9 ._-]{1,255}")
SECURITY_GROUP = re.compile(r"sg-[0-9a-f]+")
DEFAULT_REGION = "us-east-1"
DEFAULT_CLASS = "db.t4g.micro"


@dataclass(frozen=True)
class RdsSettings:
    """`subnet_group` is empty for the default VPC and `security_groups` for a group the database gets of its own."""

    account: str
    region: str = DEFAULT_REGION
    instance_class: str = DEFAULT_CLASS
    subnet_group: str = ""
    security_groups: tuple[str, ...] = ()

    @classmethod
    def parse(cls, settings: Mapping[str, str]) -> RdsSettings:
        found = {key: (value or "").strip() for key, value in settings.items()}
        account = found.get("account", "")

        if not ACCOUNT.fullmatch(account):
            raise DatabaseProviderError(
                "the aws-rds connection needs the 12-digit AWS account ID the connect command printed"
            )

        region = found.get("region") or DEFAULT_REGION

        if not REGION.fullmatch(region):
            raise DatabaseProviderError(f"{region!r} is not an AWS region")

        instance_class = found.get("instance_class") or DEFAULT_CLASS

        if not INSTANCE_CLASS.fullmatch(instance_class):
            raise DatabaseProviderError(
                f"{instance_class!r} is not an instance class such as {DEFAULT_CLASS}"
            )

        subnet_group = found.get("subnet_group", "")

        if subnet_group and not SUBNET_GROUP.fullmatch(subnet_group):
            raise DatabaseProviderError(f"{subnet_group!r} is not a DB subnet group")

        return cls(
            account,
            region,
            instance_class,
            subnet_group,
            security_groups_of(found.get("security_groups", "")),
        )


def security_groups_of(value: str) -> tuple[str, ...]:
    """The ids in a comma-separated list."""
    groups = tuple(part.strip() for part in value.split(",") if part.strip())

    for group in groups:
        if not SECURITY_GROUP.fullmatch(group):
            raise DatabaseProviderError(f"{group!r} is not a security group id (sg-…)")

    return groups
