"""The contracts an aws/amplify deploy is made of."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from action_platform.core.context import Check

    from apx_aws.amplify.deploy.spec import Spec


class Readiness(ABC):
    """One check a deploy needs to pass, run without building or changing anything."""

    id: str

    @abstractmethod
    def run(self, spec: Spec) -> Check: ...
