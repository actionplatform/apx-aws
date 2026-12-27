"""Whether an `aws-ssm` connection works, probing a parameter under `_check/`."""

from __future__ import annotations

from collections.abc import Callable

from apx_aws.shared.secrets import check
from apx_aws.ssm.paths import ROOT, root_of
from apx_aws.ssm.session import AssumedRole
from apx_aws.ssm.store import ParameterStore


def probe_name(root: str = ROOT) -> str:
    return check.probe_in(root)


class ConnectionCheck(check.ConnectionCheck):
    def __init__(
        self,
        role: AssumedRole,
        tier: str,
        name: Callable[[str], str] = probe_name,
    ) -> None:
        super().__init__(role, name)
        self.tier = tier

    def open(self) -> ParameterStore:
        return ParameterStore(self.role.client("ssm"), self.tier)

    def root(self) -> str:
        return root_of(self.role.role)
