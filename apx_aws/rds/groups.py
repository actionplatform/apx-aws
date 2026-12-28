"""The security group a database gets of its own, named after its instance and tagged like it. A group or a rule the platform did not create is never changed."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from ipaddress import ip_network
from typing import Any

from action_platform.database_provider import DatabaseProviderError
from botocore.exceptions import BotoCoreError, ClientError

from apx_aws.rds.instances import INTERVAL, code_of, failure
from apx_aws.shared.naming.labels import MANAGED_BY, TAG

PORT = 5432
ANYWHERE = ("0.0.0.0/0", "::/0")
GONE = {"InvalidGroup.NotFound"}
EXISTS = {"InvalidGroup.Duplicate"}
HAS_RULE = {"InvalidPermission.Duplicate"}
NO_RULE = {"InvalidPermission.NotFound"}
IN_USE = {"DependencyViolation", "InvalidGroup.InUse"}
ATTEMPTS = 3
Rule = tuple[str, int | None, int | None, str]


class GroupInUse(DatabaseProviderError):
    """Something still uses the security group, so AWS keeps it."""


def blocks_of(sources: Iterable[str]) -> tuple[str, ...]:
    """The CIDR blocks a public database is opened to, any address when there are none."""
    try:
        found = dict.fromkeys(str(ip_network(s.strip(), strict=False)) for s in sources)
    except ValueError as e:
        raise DatabaseProviderError(f"a source is not a CIDR block: {e}") from e

    return tuple(found) or ANYWHERE


def rules_in(group: Mapping[str, Any]) -> set[Rule]:
    """Every inbound rule of the group, one per source."""
    found: set[Rule] = set()

    for held in group.get("IpPermissions") or []:
        sources = [
            *(r["CidrIp"] for r in held.get("IpRanges") or []),
            *(r["CidrIpv6"] for r in held.get("Ipv6Ranges") or []),
            *(p["GroupId"] for p in held.get("UserIdGroupPairs") or []),
            *(p["PrefixListId"] for p in held.get("PrefixListIds") or []),
        ]
        place = (held.get("IpProtocol", ""), held.get("FromPort"), held.get("ToPort"))
        found |= {(*place, source) for source in sources}

    return found


def permission_of(sources: Sequence[str]) -> dict[str, Any]:
    """The inbound rule that lets `sources`, CIDR blocks or group ids, reach PostgreSQL."""
    groups = [{"GroupId": s} for s in sources if s.startswith("sg-")]
    six = [{"CidrIpv6": s} for s in sources if ":" in s]
    four = [{"CidrIp": s} for s in sources if ":" not in s and not s.startswith("sg-")]
    named = {"UserIdGroupPairs": groups, "IpRanges": four, "Ipv6Ranges": six}

    return {
        "IpProtocol": "tcp",
        "FromPort": PORT,
        "ToPort": PORT,
        **{key: value for key, value in named.items() if value},
    }


def is_own(group: Mapping[str, Any], name: str) -> bool:
    tags = {tag["Key"]: tag.get("Value", "") for tag in group.get("Tags") or []}

    return tags.get(f"{TAG}:managed-by") == MANAGED_BY and tags.get("Name") == name


@dataclass(frozen=True)
class Wanted:
    """The group of one database; `blocks` empty lets in the group's own members."""

    name: str
    vpc: str
    tags: Mapping[str, str]
    blocks: tuple[str, ...] = ()

    def sources(self, group_id: str) -> tuple[str, ...]:
        return self.blocks or (group_id,)


class Groups:
    def __init__(self, ec2: Any, sleep: Callable[[float], None] = time.sleep) -> None:
        self.ec2 = ec2
        self.sleep = sleep

    def default_vpc(self) -> str:
        """The default VPC of the region, empty when it has none."""
        try:
            answer = self.ec2.describe_vpcs(
                Filters=[{"Name": "is-default", "Values": ["true"]}]
            )
        except (BotoCoreError, ClientError) as e:
            raise failure("DescribeVpcs", "default", e) from e

        found = answer.get("Vpcs") or []

        return str(found[0]["VpcId"]) if found else ""

    def default_of(self, vpc: str) -> str:
        """The default security group of `vpc`, which every VPC has."""
        found = self._find("default", vpc)

        if not found:
            raise DatabaseProviderError(f"{vpc} answers no default security group")

        return str(found[0]["GroupId"])

    def own(self, name: str) -> list[dict[str, Any]]:
        """The groups the platform created for the instance `name`."""
        return [group for group in self._find(name) if is_own(group, name)]

    def ensure(self, wanted: Wanted) -> str:
        """The id of the database's own group with its rule: the existing one, else a new one. One left by an interrupted creation with other rules is replaced."""
        found = self._existing(wanted)

        if found is not None and self._extra(found, wanted):
            self._replaceable(found)
            found = None

        if found is None:
            found = self._created(wanted)

        group_id = str(found["GroupId"])
        held = {rule[-1] for rule in rules_in(found)}
        missing = [s for s in wanted.sources(group_id) if s not in held]

        if missing:
            self._allow(group_id, missing)

        return group_id

    def narrow(self, group: Mapping[str, Any], blocks: Sequence[str]) -> None:
        """Let `blocks` in, then close the rules that let any address in; a group already closed stays as it is."""
        group_id = str(group["GroupId"])
        rules = rules_in(group)
        held = {source for *place, source in rules if place == ["tcp", PORT, PORT]}
        missing = [block for block in blocks if block not in held]
        opened = [s for s in ANYWHERE if s in held and s not in blocks]

        if not opened:
            return

        if missing:
            self._allow(group_id, missing)

        self._revoke(group_id, opened)

    def delete(self, group: Mapping[str, Any]) -> None:
        """Delete the group; GroupInUse when something still uses it."""
        group_id = str(group["GroupId"])

        for left in reversed(range(ATTEMPTS)):
            try:
                self.ec2.delete_security_group(GroupId=group_id)

                return
            except (BotoCoreError, ClientError) as e:
                if code_of(e) in GONE:
                    return

                if code_of(e) not in IN_USE:
                    raise failure("DeleteSecurityGroup", group_id, e) from e

            if left:
                self.sleep(INTERVAL)

        raise GroupInUse(f"the security group {group_id} is still in use")

    def _existing(self, wanted: Wanted) -> dict[str, Any] | None:
        found = self._find(wanted.name, wanted.vpc)

        if not found:
            return None

        if not is_own(found[0], wanted.name):
            raise DatabaseProviderError(
                f"{wanted.vpc} has a security group {wanted.name} the platform did not create"
            )

        return found[0]

    def _extra(self, group: Mapping[str, Any], wanted: Wanted) -> bool:
        """Whether the group lets in anything the database does not ask for."""
        sources = wanted.sources(str(group["GroupId"]))

        return bool(rules_in(group) - {("tcp", PORT, PORT, s) for s in sources})

    def _replaceable(self, group: Mapping[str, Any]) -> None:
        try:
            self.delete(group)
        except GroupInUse as e:
            raise DatabaseProviderError(
                f"{e} and has other rules than this database needs: "
                "delete it in the AWS console or stop using it, then try again"
            ) from e

    def _created(self, wanted: Wanted) -> dict[str, Any]:
        """The new group, or the one another call created first."""
        tags = [{"Key": key, "Value": value} for key, value in wanted.tags.items()]

        try:
            answer = self.ec2.create_security_group(
                GroupName=wanted.name,
                Description=f"PostgreSQL access to {wanted.name}",
                VpcId=wanted.vpc,
                TagSpecifications=[{"ResourceType": "security-group", "Tags": tags}],
            )
        except (BotoCoreError, ClientError) as e:
            if code_of(e) not in EXISTS:
                raise failure("CreateSecurityGroup", wanted.name, e) from e
        else:
            return {"GroupId": answer["GroupId"]}

        found = self._existing(wanted)

        if found is None or self._extra(found, wanted):
            raise DatabaseProviderError(
                f"the security group {wanted.name} is being created by another call: try again"
            )

        return found

    def _allow(self, group_id: str, sources: Sequence[str]) -> None:
        """Add the rule, waiting for a group AWS has just created to be found."""
        for left in reversed(range(ATTEMPTS)):
            try:
                self.ec2.authorize_security_group_ingress(
                    GroupId=group_id, IpPermissions=[permission_of(sources)]
                )

                return
            except (BotoCoreError, ClientError) as e:
                if code_of(e) in HAS_RULE:
                    return

                if code_of(e) not in GONE or not left:
                    raise failure("AuthorizeSecurityGroupIngress", group_id, e) from e

            self.sleep(INTERVAL)

    def _revoke(self, group_id: str, sources: Sequence[str]) -> None:
        try:
            self.ec2.revoke_security_group_ingress(
                GroupId=group_id, IpPermissions=[permission_of(sources)]
            )
        except (BotoCoreError, ClientError) as e:
            if code_of(e) not in NO_RULE:
                raise failure("RevokeSecurityGroupIngress", group_id, e) from e

    def _find(self, name: str, vpc: str = "") -> list[dict[str, Any]]:
        filters = [{"Name": "group-name", "Values": [name]}]

        if vpc:
            filters.append({"Name": "vpc-id", "Values": [vpc]})

        try:
            answer = self.ec2.describe_security_groups(Filters=filters)
        except (BotoCoreError, ClientError) as e:
            raise failure("DescribeSecurityGroups", name, e) from e

        return list(answer.get("SecurityGroups") or [])
