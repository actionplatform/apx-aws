"""Readiness for the VPC of a private database: whether the functions can join it."""

from __future__ import annotations

from action_platform.core.context import Check

from apx_aws.lambda_.abc import Readiness
from apx_aws.lambda_.deploy.network import KIND
from apx_aws.lambda_.deploy.spec import Spec


class NetworkCheck(Readiness):
    """Whether the functions run in the region of the VPC they would join; None without one."""

    id = "aws.network"

    def run(self, spec: Spec) -> Check | None:
        network = spec.context.network

        if network is None or network.kind != KIND or not network.region:
            return None

        if network.region == spec.region:
            return Check(self.id, True, f"the database's VPC is in {network.region}")

        return Check(
            self.id,
            False,
            f"the function runs in {spec.region} and the database's VPC is in {network.region}: the deploy will fail",
            severity="warning",
            fix=f"deploy the function in {network.region} or use a public database",
        )
