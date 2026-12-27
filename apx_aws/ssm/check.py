"""Whether an `aws-ssm` connection works, probing a parameter under `_check/`."""

from __future__ import annotations

from collections.abc import Callable

from apx_aws.shared.secrets import check
from apx_aws.ssm.places import Places
from apx_aws.ssm.store import ParameterStore


class ConnectionCheck(check.ConnectionCheck):
    def __init__(
        self, places: Places, name: Callable[[str], str] = check.probe_in
    ) -> None:
        super().__init__(places.legacy, name)
        self.places = places

    def open(self) -> ParameterStore:
        place = self.places.primary
        self.role = place.role

        return place.store

    def root(self) -> str:
        return self.places.primary.root
