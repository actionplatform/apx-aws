"""What `[deploy]` in the app's configuration passes to the target."""

from __future__ import annotations

from dataclasses import dataclass, field

from action_platform.core.exception import DeployError


@dataclass(frozen=True)
class Options:
    """What `[deploy]` in the app's configuration passes to the target."""

    region: str | None = None
    config: str = "samconfig.toml"
    role_arn: str | None = None
    session_name: str = "action-platform"
    app: str | None = None
    health: str = "/health"
    retain_versions: int | None = None
    function: str | None = None
    prune_versions: bool = False
    max_errors: int = 0
    max_throttles: int = 0
    health_window: int = 300
    scopes: dict[str, dict[str, str]] = field(default_factory=dict)
    main_scope: str | None = None
    shared_scopes: tuple[str, ...] = ()

    def scope_option(self, scope: str, key: str) -> str | None:
        value = (self.scopes.get(scope) or {}).get(key)

        return str(value) if value else None

    def __post_init__(self) -> None:
        if not self.shared_scopes:
            return

        if not self.main_scope:
            raise DeployError(
                "shared_scopes needs main_scope: the scope whose deploy updates the shared stack"
            )

        if self.main_scope in self.shared_scopes:
            raise DeployError(
                f"main_scope {self.main_scope!r} cannot also be in shared_scopes"
            )
