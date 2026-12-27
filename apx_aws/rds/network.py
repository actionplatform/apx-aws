"""Where in the network an instance goes when it is created, how it leaves its own security group before it is deleted, and who reaches it."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from action_platform.abc.network import Origin
from action_platform.database_provider import (
    Access,
    DatabaseProviderError,
    DatabaseSpec,
    Reach,
)
from botocore.exceptions import BotoCoreError, ClientError

from apx_aws.rds.groups import Groups, Wanted, blocks_of
from apx_aws.rds.instances import Move, failure
from apx_aws.rds.naming import tags_of
from apx_aws.rds.settings import RdsSettings
from apx_aws.rds.state import KIND, groups_of


def placed(
    spec: DatabaseSpec, name: str, settings: RdsSettings, rds: Any, groups: Groups
) -> RdsSettings:
    """`settings` with the security groups the new instance takes: the ones given to a private one, else one of its own."""
    if settings.security_groups:
        return settings

    public = spec.access == "public"
    vpc = _vpc_of(settings.subnet_group, rds) or groups.default_vpc()

    if not vpc:
        fix = (
            "create the default VPC, pick another region or make the database private"
            if public
            else "name a DB subnet group, create the default VPC or pick another region"
        )

        raise DatabaseProviderError(f"{settings.region} has no default VPC: {fix}")

    blocks = blocks_of(spec.sources) if public else ()
    own = groups.ensure(Wanted(name, vpc, tags_of(spec, name), blocks))

    return replace(settings, security_groups=(own,))


def move_of(
    found: Mapping[str, Any], own: Sequence[Mapping[str, Any]], groups: Groups
) -> Move | None:
    """How the instance leaves its own group, and the groups it gets back when it is not deleted; None when it has no group of its own."""
    if not own:
        return None

    ids = tuple(str(group["GroupId"]) for group in own)
    held = groups_of(found)
    default = groups.default_of(str(own[0]["VpcId"]))

    if set(ids) & set(held):
        return Move(away=(default,), back=held)

    return Move(away=(), back=ids[:1] if held == (default,) else held)


def reach_of(access: Access, origin: Origin) -> Reach:
    if access == "public":
        return Reach(True)

    if origin.joins == KIND:
        return Reach(
            True,
            "a function in the database's VPC has no outbound internet unless its subnets "
            "route through a NAT gateway, which the platform does not create",
        )

    return Reach(
        False,
        "a private RDS database answers only inside its VPC, and the platform cannot put "
        f"{origin.target or 'this app'} in one",
    )


def _vpc_of(subnet_group: str, rds: Any) -> str:
    if not subnet_group:
        return ""

    try:
        answer = rds.describe_db_subnet_groups(DBSubnetGroupName=subnet_group)
    except (BotoCoreError, ClientError) as e:
        raise failure("DescribeDBSubnetGroups", subnet_group, e) from e

    found = answer.get("DBSubnetGroups") or [{}]
    vpc = str(found[0].get("VpcId") or "")

    if not vpc:
        raise DatabaseProviderError(f"the DB subnet group {subnet_group} names no VPC")

    return vpc
