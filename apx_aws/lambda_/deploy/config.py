"""What the stage's `samconfig.toml` says, which is optional."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from apx_aws.lambda_.deploy.spec import Spec


@dataclass(frozen=True)
class SamConfig:
    spec: Spec

    @property
    def exists(self) -> bool:
        return self.spec.files.exists(self.spec.options.config)

    @property
    def params(self) -> dict[str, Any]:
        """The stage's `[<env>.deploy.parameters]` in samconfig.toml, empty when the file or the table is missing."""
        return (
            self.spec.samconfig.get(self.spec.config_env, {})
            .get("deploy", {})
            .get("parameters", {})
        )

    @property
    def declared_capabilities(self) -> list[str]:
        """`capabilities` of the stage in samconfig.toml, empty when it sets none."""
        value = self.params.get("capabilities")

        if isinstance(value, str):
            return value.replace('"', " ").split()

        return [str(item) for item in value or []]
