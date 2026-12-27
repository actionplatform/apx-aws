"""Whether an `aws-rds` connection works: assume its role, read an instance, then find the subnet group and the security groups it names. Nothing is created."""

from __future__ import annotations

from collections.abc import Callable

from action_platform.database_provider import DatabaseProviderError, Step
from botocore.exceptions import BotoCoreError, ClientError

from apx_aws.rds.instances import Instances, failure
from apx_aws.rds.naming import prefix_of
from apx_aws.rds.session import AssumedRole


class ConnectionCheck:
    def __init__(self, role: AssumedRole) -> None:
        self.role = role
        self.settings = role.settings

    def run(self) -> list[Step]:
        """The steps up to the first that fails."""
        wanted: list[tuple[str, Callable[[], str]]] = [
            ("assume role", self._assume),
            ("read databases", self._read),
        ]

        if self.settings.subnet_group:
            wanted.append(("subnet group", self._subnet_group))

        if self.settings.security_groups:
            wanted.append(("security groups", self._security_groups))

        steps: list[Step] = []

        for name, run in wanted:
            try:
                steps.append(Step(name, True, run()))
            except DatabaseProviderError as e:
                steps.append(Step(name, False, str(e)))

                break

        return steps

    def _assume(self) -> str:
        self.role.client("rds")

        return self.role.arn

    def _read(self) -> str:
        name = f"{prefix_of(self.role.key, self.role.organization)}check"
        Instances(self.role.client("rds")).find(name)

        return self.settings.region

    def _subnet_group(self) -> str:
        name = self.settings.subnet_group

        try:
            answer = self.role.client("rds").describe_db_subnet_groups(
                DBSubnetGroupName=name
            )
        except (BotoCoreError, ClientError) as e:
            raise failure("DescribeDBSubnetGroups", name, e) from e

        found = answer.get("DBSubnetGroups") or [{}]

        return f"{name} in {found[0].get('VpcId') or 'its VPC'}"

    def _security_groups(self) -> str:
        names = ", ".join(self.settings.security_groups)

        try:
            self.role.client("ec2").describe_security_groups(
                GroupIds=list(self.settings.security_groups)
            )
        except (BotoCoreError, ClientError) as e:
            raise failure("DescribeSecurityGroups", names, e) from e

        return names
