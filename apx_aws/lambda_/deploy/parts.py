"""The responsibilities of one deploy, wired to one identity."""

from __future__ import annotations

from dataclasses import dataclass

from apx_aws.lambda_.abc import Alias, Labelling, Sam, Stack
from apx_aws.shared.abc import Access


@dataclass(frozen=True)
class Parts:
    """Every responsibility wired to one identity."""

    access: Access
    stack: Stack
    sam: Sam
    alias: Alias
    labelling: Labelling
